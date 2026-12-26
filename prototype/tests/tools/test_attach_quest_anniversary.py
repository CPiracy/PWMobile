"""Check the configurable anniversary calendar and its binding to numeric quest data."""

from pathlib import Path

import pytest
from attach_quest_anniversary import Anniversary, catalog_rule, delivery, show_effects

from pwm.config.base import read_profile_document
from pwm.config.scenario import decode_nulls
from pwm.game.global_missions import parse_missions

PACK = Path(__file__).parents[2] / "config" / "acceptance" / "quest-anniversary.toml"


def test_anniversary_uses_adjacent_calendar_intervals_and_six_unique_sites():
    """Admit each launch and observation once per day following the letter."""
    schedule = Anniversary.model_validate(read_profile_document(PACK))
    assert {site.scene for site in schedule.locations} == {4, 6, 11, 34, 38, 91}
    assert len({key for site in schedule.locations for key in (site.launch, site.watch)}) == 12
    letter, shows = schedule.windows()
    assert letter["ends_at"] == shows["starts_at"]
    assert shows["ends_at"] - letter["starts_at"] == 14 * 86400
    row = delivery(schedule, 20, {"experience": 1, "silver": 1})
    mission = parse_missions(decode_nulls([row]))[schedule.letter_id]
    assert mission.deliver_on_arrival
    assert mission.offer_window.model_dump() == letter


@pytest.mark.parametrize("change", ["order", "duplicate", "scene", "selector", "calendar"])
def test_anniversary_rejects_incompatible_actor_pairs(change):
    """Stop duplicate routes and unreachable launch calendars at pack load."""
    data = read_profile_document(PACK)
    first, second = data["locations"][:2]
    if change == "order":
        data["starts_at"] = 0
    elif change == "duplicate":
        second["watch"] = first["watch"]
    elif change == "scene":
        second["scene"] = first["scene"]
    elif change == "selector":
        first["watch"] = data["letter_id"]
    else:
        data["days"] = 1
    with pytest.raises(ValueError):
        Anniversary.model_validate(data)


@pytest.mark.parametrize("change", [None, "parent", "map", "operation", "repeat", "limit", "empty", "wrong_action"])
def test_festival_admission_cannot_silently_drop_a_foreign_chain(change):
    """Match the native family, objective, place, repeat and independent level gate."""
    rule = {"m_LowLevel": 20, "m_IsLoop": 1, "m_PreMisIDAnd": [-1]}
    fields = {"LogicID0": "4", "IsCanAbandon": "0", "AutoAccept": "0", "AutoComit": "0"}
    link = (False, {}, (19, 50))
    if change == "parent":
        rule["m_PreMisIDAnd"] = [34]
    elif change == "map":
        fields["LogicID0"] = "38"
    elif change == "operation":
        link = (False, {}, (19, 51))
    elif change == "repeat":
        rule["m_IsLoop"] = -1
    elif change == "limit":
        rule["m_LowLevel"] = 0
    elif change == "wrong_action":
        fields["AutoAccept"] = "1"
    if change is not None:
        with pytest.raises(ValueError):
            catalog_rule(171, "launch", 4, fields, link, rule, [] if change == "empty" else [1])
    else:
        assert catalog_rule(171, "launch", 4, fields, link, rule, [1]) == 20


def test_profession_sentinels_do_not_create_items_or_hide_conditional_rewards():
    """Distinguish empty slots from a non-universal class reward."""
    from attach_quest_anniversary import festival_rewards

    row = {
        "m_ToolID": [-1],
        "m_ToolNum": [0],
        "m_ItemID": [-1],
        "m_ItemNum": [0],
        "m_ProItemID": [0, -1],
        "m_ProNum": [-1, 0],
        "m_Money": 0,
        "m_Exp": 0,
        "m_BindYuanBao": 0,
        "m_SkillSoul": 0,
        "m_Sense": 0,
        "m_GoldIssueRandomId": 0,
        "m_ChoosedID": 0,
        "m_TitleID": 0,
    }
    fallback = {"experience": 1}
    assert festival_rewards(1, row, {0, 1}, fallback) == fallback
    shared = row | {"m_ProItemID": [2, 2], "m_ProNum": [4, 4]}
    assert festival_rewards(1, shared, {0, 1}, fallback) == {"items": [{"item_id": 2, "quantity": 4}]}
    for changed in ({"m_ProNum": [4, 1]}, {"m_ProNum": [0, 0]}, {"m_ChoosedID": 3}):
        with pytest.raises(ValueError):
            festival_rewards(1, shared | changed, {0, 1}, fallback)


def test_effect_selection_requires_actual_playable_rows():
    """Reject effects with no playback or no client resource."""
    catalog = {2: {"m_PlayTime": 6, "m_EffectId": 10}, 1: {"m_PlayTime": 6, "m_EffectId": 100}}
    assert show_effects(catalog) == [1, 2]
    for key in ("m_PlayTime", "m_EffectId"):
        catalog[2][key] = 0
        with pytest.raises(ValueError):
            show_effects(catalog)
        catalog[2][key] = 6

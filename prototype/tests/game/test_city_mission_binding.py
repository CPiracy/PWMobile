"""Bind only public letter routes with both entrance and arrival anchored to existing contacts."""

from dataclasses import replace

import pytest
from test_city_mission_portal import CITY, ENTRY, LETTER, PRIOR, SOURCE, SPAWN, WALK, profile

from pwm.config.mission_rules import Rule, bind_letter_portal


def invitation():
    """Build a grounded departure report followed by a single automatic letter."""
    start, dest, missions = profile()
    start = replace(start, mission_portal=None)
    report, letter, _ = missions
    report["turn_in_npc"] = report["npc"]
    letter["prerequisite_any_of"] = [PRIOR]
    return {SOURCE: start, CITY: dest}, {PRIOR: report, LETTER: letter}


def test_city_entrance_and_arrival_follow_current_public_scenes():
    """Use the invitation's source NPC and city spawn, without copying any coordinates."""
    scenes, missions = invitation()
    bind_letter_portal(WALK, 992, LETTER, CITY, missions, scenes)
    (portal,) = scenes[SOURCE].mission_portals
    assert (portal.portal_id, portal.mission_id) == (992, WALK)
    assert portal.entrance.position == SPAWN
    assert portal.entrance.radius == 0.2
    assert (portal.destination_scene, portal.destination) == (CITY, ENTRY)
    assert not scenes[CITY].mission_portals
    with pytest.raises(ValueError, match="distinct"):
        bind_letter_portal(WALK, 992, LETTER, CITY, missions, scenes)


@pytest.mark.parametrize("error", ["foreign", "missing", "ambiguous", "local", "no_contact", "unverified"])
def test_invalid_public_departure_leaves_no_portal(error):
    """Reject guessed handoffs and unverified scene changes."""
    scenes, missions = invitation()
    city = CITY
    if error == "foreign":
        missions[PRIOR]["scene_class"] = CITY
    elif error == "missing":
        del missions[PRIOR]
    elif error == "ambiguous":
        missions[LETTER]["prerequisite_any_of"].append(345)
    elif error == "local":
        city = SOURCE
    elif error == "no_contact":
        del missions[PRIOR]["turn_in_npc"]
    else:
        scenes[CITY] = replace(scenes[CITY], require_ground_contact=False)
    with pytest.raises(ValueError, match="public invitation"):
        bind_letter_portal(WALK, 992, LETTER, city, missions, scenes)
    assert not scenes[SOURCE].mission_portals


def test_portal_must_follow_one_ordinary_automatic_letter_walk():
    """A local portal cannot grant a manual objective or an unrelated action."""
    rule = dict(
        mission_id=WALK,
        logic_id=55,
        limit_id=1,
        bonus_id=2,
        action={"reach": {"point": "target", "radius": 0.5, "requires_interaction": False}},
        letter_portal_id=992,
        automatic_from=[{"mission_id": LETTER, "column": "NextMisID0"}],
    )
    assert Rule.model_validate(rule).letter_portal_id == 992
    assert Rule.model_validate(dict(rule, temporary_report=True)).temporary_report
    with pytest.raises(ValueError):
        Rule.model_validate(dict(rule, temporary_report=True, letter_portal_id=None))
    for changes in ({"automatic_from": None}, {"action": {"speak": True}}, {"letter_portal_id": 0}):
        with pytest.raises(ValueError):
            Rule.model_validate(rule | changes)

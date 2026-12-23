"""Validate authored admission gates and the ordinary mission acceptance path."""

import sqlite3
from contextlib import closing

import pytest

from pwm.config.mission_access import MissionAccess
from pwm.game.global_missions import (
    COMPLETED,
    TURNED_IN,
    initialize_missions,
    mission_stage,
    parse_missions,
)

NPC = {"data_id": 602, "position": [1, 2, 3], "radius": 2}


def profile(key, **settings):
    """Return an ordinary independently configurable dialogue profile."""
    return {
        "scene_class": 6,
        "mission_id": key,
        "npc": NPC,
        "action": {"speak": True},
        "prerequisite_id": None,
        **settings,
    }


@pytest.mark.parametrize(
    "value",
    [
        None,
        "level",
        {"races": [1]},
        {"misspelled": 3},
        {"min_level": True},
        {"min_level": 0},
        {"professions": []},
        {"professions": [-1]},
        {"professions": [0, 0]},
        {"any_of": [3, 3]},
        {"all_of": [5]},
        {"excluded": [0]},
        {"any_of": [3], "excluded": [3]},
        {"any_of": [3], "all_of": [3]},
    ],
)
def test_invalid_access(value):
    """Reject non-dicts, unknown keys, invalid IDs and intersecting constraints."""
    with pytest.raises(ValueError):
        MissionAccess.parse(value, 5)


def test_access_reasons():
    """Use turn-in stages for prerequisites and all started stages for exclusions."""
    access = MissionAccess.parse(
        {
            "min_level": 5,
            "professions": [0],
            "any_of": [1, 2],
            "all_of": [3],
            "excluded": [4],
        },
        5,
    )
    assert access.reasons({"level": 4, "profession": 1}, {1: COMPLETED, 3: COMPLETED, 4: 1}) == (
        "min_level",
        "professions",
        "any_of",
        "all_of",
        "excluded",
    )
    assert access.reasons({"level": 5, "profession": 0}, {2: TURNED_IN, 3: TURNED_IN}) == ()


def test_gate_is_checked_for_the_current_owner_in_acceptance_transaction():
    """A different role and a merely completed mission cannot unlock an authored gate."""
    missions = parse_missions(
        [
            profile(1),
            profile(2, prerequisite_id=1),
            profile(3, prerequisite_id=1, access={"min_level": 5, "professions": [0], "all_of": [2]}),
        ]
    )
    goal = missions[3]
    with closing(sqlite3.connect(":memory:")) as database:
        database.execute("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY, profession INTEGER)")
        database.execute("CREATE TABLE global_role_stats (character_id INTEGER PRIMARY KEY, level INTEGER)")
        database.execute("INSERT INTO global_roles VALUES (10,0),(20,1)")
        database.execute("INSERT INTO global_role_stats VALUES (10,4),(20,6)")
        initialize_missions(database)
        for role_id in (10, 20):
            assert missions[1].accept(database, role_id)
            assert missions[1].advance(database, role_id, 1, COMPLETED)
            assert missions[1].advance(database, role_id, COMPLETED, TURNED_IN)
            assert missions[2].accept(database, role_id)
            assert missions[2].advance(database, role_id, 1, COMPLETED)
        assert not goal.accept(database, 10)
        assert missions[2].advance(database, 10, COMPLETED, TURNED_IN)
        assert not goal.accept(database, 10)
        database.execute("UPDATE global_role_stats SET level=5 WHERE character_id=10")
        assert goal.accept(database, 10)
        assert not goal.accept(database, 20)
        assert not goal.accept(database, 10)


@pytest.mark.parametrize("required", [{"all_of": [3]}, {"any_of": [3, 4]}, {"excluded": [1]}])
def test_access_requires_available_predecessors(required):
    """Reject gates whose mandatory source or every available route is missing."""
    with pytest.raises(ValueError, match="access"):
        parse_missions([profile(1), profile(2, prerequisite_id=1, access=required)])


@pytest.mark.parametrize("final", [{"professions": [1]}, {"excluded": [1]}])
def test_access_constraints_follow_every_mission_in_the_route(final):
    """Reject gates incompatible with the only route even through a neutral step."""
    chain = [
        profile(1, access={"professions": [0]}),
        profile(2, prerequisite_id=1),
        profile(3, prerequisite_id=2, access=final),
    ]
    with pytest.raises(ValueError, match="every prerequisite"):
        parse_missions(chain)
    chain[1]["prerequisite_id"] = None
    assert 3 in parse_missions(chain)


def test_access_checks_only_its_referenced_history():
    """Ignore unrelated records while retrieving all requested stages for this role."""
    from pwm.db.missions import access_stages

    with closing(sqlite3.connect(":memory:")) as database:
        initialize_missions(database)
        missions = parse_missions([profile(1), profile(2), profile(3)])
        for key in missions:
            assert missions[key].accept(database, 10)
        assert missions[1].accept(database, 20)
        assert access_stages(database, 10, (2, 3, 7)) == {2: 1, 3: 1}
        assert access_stages(database, 20, (2, 3, 7)) == {}


def test_automatic_target_rejects_access_before_parent_can_reward():
    """Do not introduce a domain gate that rolls back the parent's successful submission."""
    with pytest.raises(ValueError, match="access"):
        parse_missions(
            [
                profile(1, auto_accept_next=2),
                profile(
                    2,
                    prerequisite_id=1,
                    npc=None,
                    turn_in_npc=NPC,
                    access={"min_level": 5},
                ),
            ]
        )


def test_starting_gate_rejected_before_role_creation():
    """Keep role creation transactional and free of unsatisfied configured gates."""
    with pytest.raises(ValueError, match="access"):
        parse_missions(profile(1, npc=None, turn_in_npc=NPC, start_professions=[0], access={"min_level": 5}))


def test_choice_gate_rejected_before_parent_receipt():
    """An inaccessible choice successor cannot invalidate a parent's turn-in transaction."""
    with pytest.raises(ValueError, match="access"):
        parse_missions(
            [
                profile(1, action={"choose_branch": {"left_mission_id": 2, "right_mission_id": 3}}),
                profile(
                    2, npc=None, turn_in_npc=NPC, prerequisite_id=1, choice_prerequisite=1, access={"min_level": 5}
                ),
                profile(3, npc=None, turn_in_npc=NPC, prerequisite_id=1, choice_prerequisite=1),
            ]
        )


def test_client_invitation_does_not_skip_access_gate():
    """A client-invited objective still needs the real owner's access facts."""
    missions = parse_missions(
        [
            profile(1),
            profile(
                2,
                npc=None,
                prerequisite_id=1,
                client_accept={"logic_id": 865, "min_level": 1, "profession": 0},
                turn_in_on_interaction=True,
                action={"position": [2, 2, 3], "radius": 2, "requires_interaction": True},
                access={"min_level": 3},
            ),
        ]
    )
    with closing(sqlite3.connect(":memory:")) as database:
        database.execute("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY, profession INTEGER)")
        database.execute("CREATE TABLE global_role_stats (character_id INTEGER PRIMARY KEY, level INTEGER)")
        database.execute("INSERT INTO global_roles VALUES (10,0)")
        database.execute("INSERT INTO global_role_stats VALUES (10,2)")
        initialize_missions(database)
        assert missions[1].accept(database, 10)
        assert missions[1].advance(database, 10, 1, COMPLETED)
        assert missions[1].advance(database, 10, COMPLETED, TURNED_IN)
        assert not missions[2].accept(database, 10)
        assert mission_stage(database, 10, 1) == TURNED_IN
        database.execute("UPDATE global_role_stats SET level=3 WHERE character_id=10")
        assert missions[2].accept(database, 10)

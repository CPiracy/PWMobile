"""Account for mandatory starter missions when tracing profession-specific prerequisite routes."""

import pytest

from pwm.api.local_world import LocalWorldServer
from pwm.config.acceptance import acceptance_gaps, starting_chain_frontiers
from pwm.db import missions
from pwm.game.global_game import GlobalGameServer, Scene
from pwm.game.global_missions import parse_missions


def route_profile(alternative, abandonable=False):
    """Provide one excluded branch and an optional independent alternative.

    Args:
        alternative: Whether a compatible second branch is configured.
        abandonable: Whether profession one's starter can be abandoned.

    Returns:
        Source scene and game options.
    """
    scene = Scene(11, (0, 0, 0), start_professions=(1, 2), intro_cutscene=110)
    contact = {"data_id": 2001, "position": [0, 0, 0], "radius": 1}
    ready = {"complete_on_accept": True}
    quests = [
        {
            "mission_id": key,
            "scene_class": 11,
            "npc": None,
            "prerequisite_id": None,
            "start_professions": [job],
            "can_abandon": abandonable and job == 1,
            "turn_in_npc": contact,
            "action": ready,
        }
        for key, job in [(900, 1), (901, 2)]
    ]
    quests.append(
        {
            "mission_id": 902,
            "scene_class": 11,
            "npc": contact,
            "prerequisite_id": None,
            "excluded_missions": [900],
            "action": ready,
        }
    )
    if alternative:
        quests.append(
            {
                "mission_id": 903,
                "scene_class": 11,
                "npc": contact,
                "prerequisite_id": 900,
                "action": ready,
            }
        )
    quests.append(
        {
            "mission_id": 904,
            "scene_class": 11,
            "npc": contact,
            "prerequisite_any_of": [902, 903] if alternative else [902],
            "action": ready,
        }
    )
    stats = {"max_hp": 100, "max_mp": 50, "strength": 1, "dexterity": 1, "vitality": 1, "magic": 1}
    options = {
        "quest": quests,
        "starting_stats": {"1:0": stats, "2:0": stats},
        "progression": {"1": {"exp_required": 2, "stat_increases": {"strength": 1}}},
        "level_gate": {
            "max_auto_level": 1,
            "server_level": 2,
            "season_prepare_start_level": 2,
            "unlock_time": 1,
            "required_mission": 904,
        },
    }
    return scene, options


@pytest.mark.parametrize(("alternative", "abandonable"), [(False, False), (True, False), (False, True)])
def test_preflight_honors_starters_when_selecting_a_profession_route(alternative, abandonable):
    """Report the unreachable profession unless another required route is open.

    Args:
        alternative: Whether the compatible OR route is available.
        abandonable: Whether the otherwise excluded starter can be abandoned.
    """
    scene, options = route_profile(alternative, abandonable)
    gaps = [gap for gap in acceptance_gaps(scene, options) if gap.startswith("Level gate: mission")]
    expected = (
        []
        if alternative or abandonable
        else ["Level gate: mission 904 has no route at or below level 1 for profession 1"]
    )
    assert gaps == expected


@pytest.mark.parametrize("alternative", [False, True])
def test_runtime_starter_exclusion_and_rewardless_alternative_turn_ins(alternative, tmp_path):
    """Keep the starter recorded after its rewardless turn-in and require a completed alternative.

    Args:
        alternative: Whether profession one has a compatible route.
        tmp_path: Disposable directory for the game database.
    """
    scene, options = route_profile(alternative)
    with (
        LocalWorldServer(
            tmp_path / "route.sqlite3", port=0, accounts={"local": "local-starter-route-exclusion-synthetic"}
        ) as web,
        GlobalGameServer(web, 0, scene, send_mask=b"fixture", **options) as game,
    ):
        for profession, name in [(1, "FirstRoute"), (2, "SecondRoute")]:
            role = game.create_role("local", name, {2: 0, 3: profession}, [])["id"]
            starter = game.missions[899 + profession]
            bridge = game.missions[902]
            final = game.missions[904]
            assert game.grant_experience("local", role, 6)
            assert game.advance_level("local", role) is None
            if profession == 1:
                assert game.change_mission("local", role, bridge, commit=False) is None
                if alternative:
                    assert game.change_mission("local", role, game.missions[903], commit=False) is None
            assert game.change_mission("local", role, starter, commit=True) is not None
            assert game.change_mission("local", role, final, commit=False) is None
            if profession == 1:
                assert game.change_mission("local", role, bridge, commit=False) is None
                if alternative:
                    bridge = game.missions[903]
            with web.transaction() as db:
                assert missions.mission_stage(db, role, starter.mission_id) == missions.TURNED_IN
            if profession == 1 and not alternative:
                assert game.advance_level("local", role) is None
                continue
            assert game.change_mission("local", role, bridge, commit=False) is True
            assert game.change_mission("local", role, final, commit=False) is None
            assert game.change_mission("local", role, bridge, commit=True) is not None
            assert game.change_mission("local", role, final, commit=False) is True
            assert game.change_mission("local", role, final, commit=True) is not None
            assert game.advance_level("local", role)["level"] == 2


def test_frontier_stops_at_excluded_contact_even_without_a_prerequisite():
    """Trace the first contact each profession can actually reach."""
    _, options = route_profile(False)
    missions = parse_missions(options["quest"])
    catalog = {key: (False, {"next": 902}, (2, 3)) for key in (900, 901)}
    catalog[902] = False, {"next": 905}, (2, 3)
    frontiers, _, _ = starting_chain_frontiers(catalog, missions, configured_routes=True)
    first, second = frontiers
    assert first["missing_configured_routes"] == 1
    assert first["examples"][0]["path"] == [900, 902]
    assert first["examples"][0]["prerequisites"] == []
    assert second["missing_configured_routes"] == 0
    assert second["examples"][0]["path"] == [901, 902, 905]


def test_runtime_can_abandon_an_optional_starter_before_the_excluded_branch(tmp_path):
    """Show an explicit abandonment permits a route that would otherwise be blocked.

    Args:
        tmp_path: Disposable directory for the game database.
    """
    scene, options = route_profile(False, abandonable=True)
    with (
        LocalWorldServer(
            tmp_path / "optional-route.sqlite3", port=0, accounts={"local": "local-optional-starter-route-synthetic"}
        ) as web,
        GlobalGameServer(web, 0, scene, send_mask=b"fixture", **options) as game,
    ):
        role = game.create_role("local", "OptionalStarter", {2: 0, 3: 1}, [])["id"]
        assert game.change_mission("local", role, game.missions[902], commit=False) is None
        with web.transaction(write=True) as db:
            assert game.missions[900].abandon(db, "local", role)
        assert game.change_mission("local", role, game.missions[902], commit=False) is True
        assert game.change_mission("local", role, game.missions[902], commit=True) is not None
        assert game.change_mission("local", role, game.missions[904], commit=False) is True


@pytest.mark.parametrize("mode", ["conflict", "reverse", "disjoint"])
def test_preflight_validates_order_of_automatic_missions(mode, tmp_path):
    """Match mandatory mission admission to the initial role's ordered history.

    Args:
        mode: Conflicting order, valid reverse order, or separate professions.
        tmp_path: Disposable directory for the game database.
    """
    scene, options = route_profile(False)
    first, second = options["quest"][:2]
    first["start_professions"] = [1]
    second["start_professions"] = [2] if mode == "disjoint" else [1, 2]
    if mode != "reverse":
        first["can_abandon"] = True
        second["excluded_missions"] = [900]
    else:
        first["excluded_missions"] = [901]
    options["quest"] = [first, second]
    options["level_gate"]["required_mission"] = 900
    with LocalWorldServer(
        tmp_path / "ordered-starters.sqlite3", port=0, accounts={"local": "local-ordered-starters-synthetic"}
    ) as web:
        if mode == "conflict":
            message = "Starting mission 901 excludes earlier starting mission 900 for profession 1"
            with pytest.raises(ValueError, match=message):
                acceptance_gaps(scene, options)
            with pytest.raises(ValueError, match=message):
                with GlobalGameServer(web, 0, scene, send_mask=b"fixture", **options):
                    pytest.fail("Conflicting automatic missions allowed world startup")
            assert not web.account_store.characters("local")
        else:
            assert not [
                gap
                for gap in acceptance_gaps(scene, options)
                if gap.startswith("Level gate: mission") and gap.endswith("profession 1")
            ]
            with GlobalGameServer(web, 0, scene, send_mask=b"fixture", **options) as game:
                role = game.create_role("local", "FirstOrdered", {2: 0, 3: 1}, [])["id"]
                other = game.create_role("local", "SecondOrdered", {2: 0, 3: 2}, [])["id"]
                with web.transaction() as db:
                    assert missions.mission_stage(db, role, 900) == missions.COMPLETED
                    assert missions.mission_stage(db, role, 901) == (missions.COMPLETED if mode == "reverse" else None)
                    assert missions.mission_stage(db, other, 900) is None
                    assert missions.mission_stage(db, other, 901) == missions.COMPLETED
                assert game.grant_experience("local", role, 6)
                assert game.advance_level("local", role) is None
                assert game.change_mission("local", role, game.missions[900], commit=True) is not None
                assert game.advance_level("local", role)["level"] == 2

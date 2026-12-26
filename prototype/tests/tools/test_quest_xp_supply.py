"""Validate complete natural quest XP receipts without pooling separate careers."""

from copy import deepcopy

import pytest
from quest_xp_supply import verify_xp_supply, xp_profile_id

from pwm.config.inventory import TrainingSocket
from pwm.db.missions import ACCEPTED, TURNED_IN
from pwm.game.global_game import Scene
from pwm.game.global_inventory import BagProfile


def settings():
    """Use a complete synthetic automatic level curve and one mutually exclusive choice."""
    common = {"scene_class": 6, "npc": {"data_id": 39, "position": [0, 0, 0], "radius": 1}}
    contact = common["npc"]
    quests = [
        dict(common, mission_id=1, action={"complete_on_accept": True}, experience=4),
        dict(
            common,
            mission_id=2,
            action={"choose_branch": {"left_mission_id": 3, "right_mission_id": 4}},
            experience=0,
            prerequisite_id=1,
        ),
        *[
            dict(
                common,
                mission_id=key,
                npc=None,
                turn_in_npc=contact,
                action={"speak": True},
                prerequisite_id=2,
                choice_prerequisite=2,
                experience=award,
            )
            for key, award in ((3, 6), (4, 2))
        ],
        dict(
            common,
            mission_id=5,
            prerequisite_id=3,
            action={"reach_level": 3},
            experience=0,
            access={"min_level": 3, "excluded": [4]},
        ),
        dict(
            common,
            mission_id=6,
            prerequisite_id=1,
            action={"complete_on_accept": True},
            experience=100,
            access={"min_level": 3, "excluded": [3]},
        ),
    ]
    # The two model IDs have the same valid cost curve but separate histories.
    start = {"max_hp": 10, "max_mp": 10, "strength": 1, "dexterity": 1, "vitality": 1, "magic": 1}
    return {
        "quest": quests,
        "starting_stats": {"1:0": start, "1:1": start, "2:0": start},
        "progression": {
            "automatic": {
                "max_auto_level": 3,
                "server_level": 3,
                "levels": {
                    str(level): {"exp_required": award, "stat_increases_by_profession": {"1": {}, "2": {}}}
                    for level, award in ((1, 4), (2, 6))
                },
            }
        },
    }


SOURCE = {level: {"m_Id": level, "m_ExpNeed": cost} for level, cost in ((1, 4), (2, 6), (3, 9))}


def receipt(key, before, after, stages, choice=None):
    """Build a synthetic readback of one successfully committed reward."""
    return {"mission_id": key, "before": list(before), "after": list(after), "stages": stages, "choice": choice}


def histories(primary, profile):
    """Keep the two possible outcomes on separate level-one characters."""
    identity = xp_profile_id(primary, profile)
    prefix = receipt(1, (1, 0), (2, 0), {"1": TURNED_IN})
    left = [
        prefix,
        receipt(2, (2, 0), (2, 0), {"1": TURNED_IN, "2": TURNED_IN, "3": ACCEPTED}, 3),
        receipt(3, (2, 0), (3, 0), {"1": TURNED_IN, "2": TURNED_IN, "3": TURNED_IN}),
        receipt(5, (3, 0), (3, 0), {"1": TURNED_IN, "2": TURNED_IN, "3": TURNED_IN, "5": TURNED_IN}),
    ]
    right = [
        prefix,
        receipt(2, (2, 0), (2, 0), {"1": TURNED_IN, "2": TURNED_IN, "4": ACCEPTED}, 4),
        receipt(4, (2, 0), (2, 2), {"1": TURNED_IN, "2": TURNED_IN, "4": TURNED_IN}),
    ]
    return [
        {"profile_id": identity, "model": "1:0", "receipts": left, "final": [3, 0]},
        {"profile_id": identity, "model": "1:0", "receipts": right, "final": [2, 2]},
    ]


def test_training_loadout_changes_the_composed_profile_identity():
    """Include nested profile models without relying on their string representation."""
    primary = Scene(11, (0, 0, 0))
    rules = TrainingSocket(min_level=2, loadouts={"4": {"item_id": 22505, "gem_id": 5000}})
    profile = dict(settings(), bag=BagProfile(40, {}, training_socket=rules))
    before = xp_profile_id(primary, profile)
    assert before == xp_profile_id(primary, deepcopy(profile))
    revised = rules.model_copy(update={"min_level": 5})
    assert before != xp_profile_id(primary, dict(profile, bag=BagProfile(40, {}, training_socket=revised)))


def test_loaded_bag_rules_are_part_of_the_career_identity():
    """Compare resolved inventory rules even when the profile contains typed keys."""
    primary = Scene(6, (0, 0, 0))
    profile = dict(settings(), bag=BagProfile(40, {}, auto_sell={5: {1: (1, 2)}}))
    before = xp_profile_id(primary, profile)
    assert before == xp_profile_id(primary, deepcopy(profile))
    assert before != xp_profile_id(primary, dict(profile, bag=BagProfile(40, {})))


def test_replay_rank_report_uses_the_mounted_trial_graph():
    """Use recorded trial completion for rank admission without borrowing it from another role."""
    primary = Scene(6, (0, 0, 0))
    profile = settings()
    contact = {"data_id": 39, "position": [0, 0, 0], "radius": 1}
    profile["quest"] = [
        {
            "scene_class": 6,
            "mission_id": 1,
            "npc": contact,
            "turn_in_npc": contact,
            "experience": 4,
            "action": {
                "copy_scene": {
                    "scene_class": 12,
                    "min_level": 1,
                    "profession": 1,
                    "excluded_missions": [],
                    "defeat_targets": [200],
                }
            },
        },
        {
            "scene_class": 6,
            "mission_id": 2,
            "prerequisite_id": None,
            "npc": contact,
            "turn_in_npc": contact,
            "experience": 0,
            "action": {"reach_cultivation": 11, "cultivation_trial_id": 1},
        },
    ]
    profile["cultivation"] = {"ranks": [{"rank_id": 1, "level": 11, "camp": -1, "trial_missions": [1]}]}
    identity = xp_profile_id(primary, profile)
    witness = {
        "profile_id": identity,
        "model": "1:0",
        "receipts": [
            receipt(1, (1, 0), (2, 0), {"1": TURNED_IN}),
            receipt(2, (2, 0), (2, 0), {"1": TURNED_IN, "2": TURNED_IN}),
        ],
        "final": [2, 0],
    }
    assert verify_xp_supply(primary, profile, SOURCE, [witness])["models"]["1:0"]["missions"] == [1, 2]
    false_report = witness | {"receipts": [receipt(2, (1, 0), (1, 0), {"2": TURNED_IN})], "final": [1, 0]}
    with pytest.raises(ValueError, match="Mission 2 was not admitted"):
        verify_xp_supply(primary, profile, SOURCE, [false_report])


def test_verified_supply_prefers_a_real_history_never_the_union():
    """A separate branch cannot supply the XP or prerequisite of the chosen route."""
    primary, profile = Scene(6, (0, 0, 0)), settings()
    result = verify_xp_supply(primary, profile, SOURCE, histories(primary, profile))
    assert result["models"]["1:0"]["level"] == 3
    assert result["models"]["1:0"]["mission_xp"] == 10
    assert result["models"]["1:0"]["missions"] == [1, 2, 3, 5]
    assert result["models"]["1:0"]["witnesses"] == 2
    assert result["missing_models"] == ["1:1", "2:0"]
    assert result["professions"]["1"]["highest_witnessed_level"] == 3
    assert result["professions"]["1"]["level_proved_for_all_models"] is None


@pytest.mark.parametrize("branch", [0, 1])
def test_earned_experience_follows_one_converging_menu(branch):
    """Keep the original payout of each path when both reach a common report.

    Args:
        branch: Index of the selected history.
    """
    primary, profile = Scene(6, (0, 0, 0)), settings()
    contact = profile["quest"][0]["npc"]
    for key, previous, other in ((7, 3, 8), (8, 4, 7)):
        profile["quest"].append(
            dict(
                scene_class=6,
                mission_id=key,
                npc=contact,
                prerequisite_id=previous,
                excluded_missions=[other],
                action={"choose_branch": dict(left_mission_id=9, right_mission_id=9, shared_successor=True)},
            )
        )
    profile["quest"].append(
        dict(
            scene_class=6,
            mission_id=9,
            npc=None,
            turn_in_npc=contact,
            merge_choices=True,
            prerequisite_any_of=[7, 8],
            action={"speak": True},
            experience=1,
        )
    )
    proof = histories(primary, profile)[branch]
    key = 7 + branch
    before = proof["final"]
    stages = proof["receipts"][-1]["stages"] | {str(key): TURNED_IN}
    proof["receipts"].append(receipt(key, before, before, stages | {"9": ACCEPTED}, 9))
    proof["final"] = [before[0], before[1] + 1]
    proof["receipts"].append(receipt(9, before, proof["final"], stages | {"9": TURNED_IN}))
    report = verify_xp_supply(primary, profile, SOURCE, [proof])["models"]["1:0"]
    assert report["missions"][-2:] == [key, 9]
    assert report["mission_xp"] == (11, 7)[branch]


@pytest.mark.parametrize("route", ["legacy", "left", "right", "late_choice", "unselected_sibling"])
def test_supply_replays_either_legacy_chain_or_one_selected_alternative(route):
    """Keep receipts for both entry methods and reject a history combining their payouts."""
    primary, profile = Scene(6, (0, 0, 0)), settings()
    contact = profile["quest"][0]["npc"]
    profile["quest"][2].update(choice_alternative=True, prerequisite_id=1, npc=contact)
    profile["quest"][3].update(choice_alternative=True, prerequisite_id=3, npc=contact)
    left, right = histories(primary, profile)
    start = left["receipts"][0]
    legacy_left = receipt(3, (2, 0), (3, 0), {"1": TURNED_IN, "3": TURNED_IN})
    legacy_right = receipt(4, (3, 0), (3, 2), {"1": TURNED_IN, "3": TURNED_IN, "4": TURNED_IN})
    if route == "legacy":
        proof = left | {"receipts": [start, legacy_left, legacy_right], "final": [3, 2]}
    elif route == "late_choice":
        answer = receipt(2, (3, 0), (3, 0), {"1": TURNED_IN, "2": TURNED_IN, "3": TURNED_IN, "4": ACCEPTED}, 4)
        stop = receipt(4, (3, 0), (3, 2), {"1": TURNED_IN, "2": TURNED_IN, "3": TURNED_IN, "4": TURNED_IN})
        proof = left | {"receipts": [start, legacy_left, answer, stop], "final": [3, 2]}
    elif route == "unselected_sibling":
        proof = left | {
            "receipts": [
                *left["receipts"][:3],
                receipt(4, (3, 0), (3, 2), {"1": TURNED_IN, "2": TURNED_IN, "3": TURNED_IN, "4": TURNED_IN}),
            ],
            "final": [3, 2],
        }
    else:
        proof = left if route == "left" else right

    if route in ("late_choice", "unselected_sibling"):
        with pytest.raises(ValueError, match="was not admitted"):
            verify_xp_supply(primary, profile, SOURCE, [proof])
        return
    result = verify_xp_supply(primary, profile, SOURCE, [proof])["models"]["1:0"]
    assert result["missions"] == {"legacy": [1, 3, 4], "left": [1, 2, 3, 5], "right": [1, 2, 4]}[route]


@pytest.mark.parametrize(
    "problem",
    ["seeded", "duplicate", "other_choice", "early_gate", "missing_receipt", "exclusion", "after", "stale", "final"],
)
def test_unverified_history_is_rejected(problem):
    """Never turn injected XP, stale config, or impossible route facts into proof."""
    primary, profile = Scene(6, (0, 0, 0)), settings()
    proof = deepcopy(histories(primary, profile)[0])
    receipts = proof["receipts"]
    if problem == "seeded":
        receipts[0]["before"] = [2, 0]
    elif problem == "duplicate":
        receipts.append(receipts[0])
    elif problem == "other_choice":
        receipts[2]["mission_id"] = 4
    elif problem == "early_gate":
        receipts[2], receipts[3] = receipts[3], receipts[2]
    elif problem == "missing_receipt":
        receipts.pop(1)
    elif problem == "exclusion":
        receipts.append(receipt(6, (3, 0), (3, 100), {str(key): TURNED_IN for key in (1, 2, 3, 5, 6)}))
        proof["final"] = [3, 100]
    elif problem == "after":
        receipts[0]["after"] = [3, 0]
    elif problem == "stale":
        profile["quest"][0]["experience"] = 5
    else:
        proof["final"] = [3, 200]
    with pytest.raises(ValueError):
        verify_xp_supply(primary, profile, SOURCE, [proof])


@pytest.mark.parametrize("problem", ["gap", "truncated", "different_cost"])
def test_source_curve_failure_is_explicit(problem):
    """An incomplete or incompatible source progression table cannot prove a level."""
    primary, profile = Scene(6, (0, 0, 0)), settings()
    source = deepcopy(SOURCE)
    if problem == "gap":
        source.pop(2)
    elif problem == "truncated":
        source.pop(3)
    else:
        source[2]["m_ExpNeed"] = 5
    with pytest.raises(ValueError):
        verify_xp_supply(primary, profile, source, histories(primary, profile))


def test_tcp_career_produces_independent_replayable_xp_witnesses(tmp_path):
    """Use actual mission actions from two fresh roles and validate their stored XP receipts."""
    import struct

    import test_global_game as fixture
    from loopback_client import integer
    from protocol.fixture_fields import scalar_fields
    from quest_xp_supply import reward_receipt
    from test_read_message_quest import acknowledge, packets_through_heartbeat, request_result

    from pwm.db.missions import COMPLETED
    from pwm.game.global_game import SceneNpc
    from pwm.game.global_missions import MISSION_ACCEPT, MISSION_ACCEPT_RESULT, MISSION_COMMIT, MISSION_COMMIT_RESULT
    from pwm.game.navigation import PoleGrid

    point = (0.25, 2.5, 0.25)
    cells = struct.pack("<IBBHH", 0, 1, 0, 250, 200) * 2
    ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1, 0.5, 10.0, 2, 1) + cells)
    primary = Scene(6, point, ground=ground, require_ground_contact=True, npcs=(SceneNpc(6003, 39, point, 1, 0),))
    profile = settings()
    for row in profile["quest"]:
        for field in ("npc", "turn_in_npc"):
            if row.get(field):
                row[field]["position"] = list(point)
    game_options = {
        "quest": profile["quest"],
        "starting_stats": profile["starting_stats"],
        "progression": profile["progression"],
    }
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "supply.db"
    witnesses = []
    with case.serve(primary, **game_options) as (web, game):
        for index in (0, 1):
            with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
                case.take(client, 10003)
                role = case.create(client, f"Supply{index}")
                case.read_scene(client, role, class_id=primary.class_id)
                acknowledge(client)
                history = []
                selected = (3, 4)[index]
                for key in (1, 2, selected):
                    if key != selected:
                        assert request_result(client, MISSION_ACCEPT, key, MISSION_ACCEPT_RESULT)[2] == 1
                    before = game.role("local", role)
                    if key == 2:
                        client.send(12040, integer(1, key) + integer(2, index) + integer(3, COMPLETED))
                        packets = packets_through_heartbeat(client)
                        assert [
                            dict(scalar_fields(body)) for opcode, body in packets if opcode == MISSION_COMMIT_RESULT
                        ] == [{1: key, 2: 1}]
                    else:
                        if key == selected:
                            client.send(10254, integer(1, key) + integer(3, 3) + integer(4, 6003))
                            packets_through_heartbeat(client)
                        assert request_result(client, MISSION_COMMIT, key, MISSION_COMMIT_RESULT)[2] == 1
                    after = game.role("local", role)
                    with web.transaction() as database:
                        history.append(reward_receipt(database, role, game.missions[key], before, after))
                    assert request_result(client, MISSION_COMMIT, key, MISSION_COMMIT_RESULT)[2] == 0
                    assert game.role("local", role)["experience"] == after["experience"]
                if index == 0:
                    assert request_result(client, MISSION_ACCEPT, 5, MISSION_ACCEPT_RESULT)[2] == 1
                    before = game.role("local", role)
                    assert request_result(client, MISSION_COMMIT, 5, MISSION_COMMIT_RESULT)[2] == 1
                    after = game.role("local", role)
                    with web.transaction() as database:
                        history.append(reward_receipt(database, role, game.missions[5], before, after))
                final = game.role("local", role)
                witnesses.append(
                    {
                        "profile_id": xp_profile_id(primary, profile),
                        "model": "1:0",
                        "receipts": history,
                        "final": [final["level"], final["experience"]],
                    }
                )
    result = verify_xp_supply(primary, profile, SOURCE, witnesses)
    assert result["models"]["1:0"] == {
        "missions": [1, 2, 3, 5],
        "level": 3,
        "experience": 0,
        "mission_xp": 10,
        "catalog_budget_level": 3,
        "catalog_budget_remainder": 0,
        "witnesses": 2,
    }


def test_witness_logs_reject_repeated_input_and_keep_independent_paths(tmp_path):
    """Use explicit acceptance evidence and do not count a copied log as a new run."""
    import json

    from quest_xp_supply import read_xp_witnesses

    primary, profile = Scene(6, (0, 0, 0)), settings()
    proofs = histories(primary, profile)
    log = tmp_path / "acceptance.log"
    content = "ordinary test output\n" + "\n".join(
        ". " + json.dumps({"event": "game_xp_supply_witness", **proof}) for proof in proofs
    )
    log.write_text(content, encoding="utf-8")
    assert read_xp_witnesses([log]) == proofs
    clone = tmp_path / "copy.log"
    clone.write_text(content, encoding="utf-8")
    with pytest.raises(ValueError):
        read_xp_witnesses([log, clone])


def test_earned_experience_reserve_does_not_claim_unavailable_level():
    """Keep the actual cap separate from the catalog level affordable by the earned XP."""
    primary, profile = Scene(6, (0, 0, 0)), settings()
    automatic = profile["progression"]["automatic"]
    automatic["max_auto_level"] = 2
    del automatic["levels"]["2"]
    proof = histories(primary, profile)[0]
    proof["receipts"].pop()
    proof["receipts"][-1]["after"] = proof["final"] = [2, 6]
    result = verify_xp_supply(primary, profile, SOURCE, [proof])["models"]["1:0"]
    assert result["level"] == 2 and result["experience"] == 6
    assert result["mission_xp"] == 10 and result["catalog_budget_level"] == 3

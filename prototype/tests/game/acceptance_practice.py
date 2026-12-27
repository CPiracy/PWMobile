"""Verify the assembled Practice profile and native breakthrough receipts over TCP."""

import json
from contextlib import contextmanager
from pathlib import Path

import test_heavenfall as fixture
from acceptance_profile import load_profile, serve_profile
from acceptance_starts import walk_to_guide
from protocol.fixture_fields import blob, integer, scalar_fields
from sqlalchemy import select as select_rows
from test_global_game import TEST_KEY

from pwm.db import missions, roles
from pwm.db.practice import Breakthrough
from pwm.game import global_practice as practice
from pwm.game.global_inventory import load_bag
from pwm.game.global_shop import SILVER_COIN, save_wallet_balance, wallet_balance


def test_profile_practice(tmp_path):
    """Complete configured ranks and native breakthrough stages with persistent receipts.

    Args:
        tmp_path: Private directory for the disposable acceptance database.
    """
    profile = load_profile()
    files, _, _, options = profile
    nodes = [node for node in options["practice"] if node["profession"] == 4]
    assert files.model.game.breakthrough_bonus == 0.5
    inspired_path = (
        Path(__file__).resolve().parents[3] / "experiments/progression_profiles/global-17990-inspired-blademaster.json"
    )
    inspired = json.loads(inspired_path.read_text(encoding="utf-8"))
    by_id = {node["node_id"]: node for node in nodes}
    expected_ranks = {node["node_id"]: len(node.get("ranks", [{}])) for node in nodes}
    assert len(nodes) == len(expected_ranks) == 79
    assert sum(expected_ranks.values()) == 261
    case = fixture.HeavenfallEntry()

    def send(client, command, value=None, count=None):
        """Read the response to one ordinary local TCP action."""
        request = b"" if value is None else integer(1, value)
        if count is not None:
            request += integer(2, count)
        client.send(command, request)
        return dict(case.replies(client))

    def select(client, role):
        """Select the saved Blademaster and acknowledge its city."""
        case.take(client, 10003)
        packets = send(client, 11271, role)
        assert dict(scalar_fields(packets[12354])) == {1: 0, 2: role}
        assert dict(scalar_fields(packets[10954]))[1] == 11
        ack = send(client, 10276, 1)
        return packets, ack

    def turn_in(client, mission):
        """Check the delivery's success and its idempotent refusal."""
        assert dict(scalar_fields(send(client, 12895, mission)[12550])) == {1: mission, 2: 1}
        assert dict(scalar_fields(send(client, 12895, mission)[12550])) == {1: mission, 2: 0}

    def state(stage, level, chance=0):
        """Encode one native breakthrough state."""
        return blob(1, integer(1, stage) + integer(2, int(level > 0)) + integer(3, level) + integer(4, chance))

    def check_rejected(client, command, value, count=None):
        """Require that a refused practice action has no rank or result update."""
        packets = send(client, command, value, count)
        assert not {
            practice.UPGRADE_RESPONSE,
            practice.BREAKTHROUGH_UPDATE,
            practice.BREAKTHROUGH_RESULT,
            10408,
        }.intersection(packets)

    def quantity(web, role):
        """Read the remaining 2075 pills from the ordinary inventory."""
        with web.transaction() as db:
            return sum(stack.quantity for stack in load_bag(db, role).values() if stack.item_id == 2075)

    def verify_balance(web, game, role, expected):
        """Read the selected role's silver through the normal wallet store."""
        with web.transaction() as db:
            assert wallet_balance(db, role, SILVER_COIN, game.wallet_defaults[SILVER_COIN]) == expected

    @contextmanager
    def serve():
        """Reopen the selected profile on new disposable loopback listeners."""
        with serve_profile(profile, tmp_path / "practice.sqlite3", {"local": TEST_KEY}) as (web, game):
            assert all(rule.chance_per_pill == 50 for rule in game.practice_breakthroughs.values())
            yield web, game

    with serve() as (web, game):
        role = game.create_role("local", "PracticeAcceptance", {2: 0, 3: 4}, [])["id"]
        scene = game.scenes[11]
        campaign = 2274 in game.missions
        if campaign:
            inspired[0]["mission_id"] = 2274
            assert game.missions[2274].cultivation_trial_id == 338
            with web.transaction(write=True) as db:
                for key in (338, 1959, 2002):
                    assert missions.accept(db, role, key, missions.TURNED_IN, None)
                position = game.missions[2273].npc.area.position
                assert roles.update_role_position(db, "local", role, position, scene, scene.ground_profile)
        assert [by_id[node["node_id"]] for node in inspired] == inspired
        with case.connect(game, case.ticket(web, TEST_KEY)[1]) as client:
            select(client, role)
            send(client, 11841, scene.intro_cutscene)
            if not campaign:
                walk_to_guide(client, scene, game.missions[105])
                case.replies(client)
                with web.transaction() as db:
                    assert missions.mission_stage(db, role, 105) == missions.COMPLETED
                turn_in(client, 105)
            with web.transaction(write=True) as db:
                roles.save_stats(db, role, level=9)
                save_wallet_balance(db, role, SILVER_COIN, 5000)
            assert game.grant_item("local", role, 2075, 5)
            case.replies(client)
            before = game.role("local", role)
            assert game.physical_attack_report(role)["effective"] == (23, 23)
            wire_before = dict(scalar_fields(dict(scalar_fields(send(client, 12356)[10333]))[1]))
            assert wire_before[7] == before["max_hp"]
            assert (wire_before[67], wire_before[68]) == (23, 23)
            check_rejected(client, practice.UPGRADE_REQUEST, 5020)
            check_rejected(client, practice.UPGRADE_REQUEST, 5021)
            check_rejected(client, practice.UPGRADE_REQUEST, 5022)
            check_rejected(client, practice.UPGRADE_REQUEST, 5191)
            verify_balance(web, game, role, 5000)
            assert 10482 in send(client, 11257, 2273)
            with web.transaction() as db:
                assert missions.mission_stage(db, role, 2273) == missions.COMPLETED
            check_rejected(client, practice.UPGRADE_REQUEST, 5020)
            turn_in(client, 2273)
            if campaign:
                check_rejected(client, practice.UPGRADE_REQUEST, 5020)
                assert 10482 in send(client, 11257, 2274)
                with web.transaction() as db:
                    assert missions.mission_stage(db, role, 2274) == missions.COMPLETED
                check_rejected(client, practice.UPGRADE_REQUEST, 5020)
                verify_balance(web, game, role, 5000)
                turn_in(client, 2274)
            check_rejected(client, practice.UPGRADE_REQUEST, 5021)
            check_rejected(client, practice.UPGRADE_REQUEST, 5022)
            with web.transaction(write=True) as db:
                roles.save_stats(db, role, level=178)
            check_rejected(client, practice.UPGRADE_REQUEST, 5191)
            with web.transaction(write=True) as db:
                roles.save_stats(db, role, level=179)
            assert quantity(web, role) == 5
            for index, node in enumerate(nodes):
                for rank in range(1, expected_ranks[node["node_id"]] + 1):
                    packets = send(client, practice.UPGRADE_REQUEST, node["node_id"])
                    assert dict(scalar_fields(packets[practice.UPGRADE_RESPONSE])) == {1: node["node_id"], 2: rank}
                check_rejected(client, practice.UPGRADE_REQUEST, node["node_id"])
                if index < 3:
                    expected_attack = ((23, 23), (23, 38), (38, 38))[index]
                    stats = dict(scalar_fields(dict(scalar_fields(send(client, 12356)[10333]))[1]))
                    assert (stats[67], stats[68]) == expected_attack
                    assert game.physical_attack_report(role)["effective"] == expected_attack
                if index == 2:
                    verify_balance(web, game, role, 500)
                    assert game.role("local", role)["max_hp"] == before["max_hp"] + 15
                    assert game.physical_attack_report(role)["effective"] == (38, 38)
                    assert game.practice[5021].bonus_for_rank(1) == {"physical_attack_max": 15}
                    assert game.practice[5022].bonus_for_rank(1) == {"physical_attack_min": 15}
            verify_balance(web, game, role, 242)
            check_rejected(client, practice.BREAKTHROUGH_OPEN, 17)
            check_rejected(client, practice.BREAKTHROUGH_CHARGE, 17, 0)
            assert 10482 in send(client, 11257, 4212)
            with web.transaction() as db:
                assert missions.mission_stage(db, role, 4212) == missions.COMPLETED
            check_rejected(client, practice.BREAKTHROUGH_OPEN, 17)
            turn_in(client, 4212)
            check_rejected(client, practice.BREAKTHROUGH_OPEN, 19)
            check_rejected(client, practice.BREAKTHROUGH_CHARGE, 17, 0)
            assert send(client, practice.BREAKTHROUGH_OPEN, 17)[practice.BREAKTHROUGH_UPDATE] == state(17, 1)
            assert send(client, practice.BREAKTHROUGH_CHARGE, 17, 0)[practice.BREAKTHROUGH_UPDATE] == state(17, 1, 50)
            assert quantity(web, role) == 4

    granted = {}
    with serve() as (web, game), case.connect(game, case.ticket(web, TEST_KEY)[1]) as client:
        packets, ack = select(client, role)
        assert packets[practice.BREAKTHROUGH_SYNC] == state(17, 1, 50) + state(19, 0)
        assert 130 in [value for tag, value in scalar_fields(ack[10433]) if tag == 1]
        assert quantity(web, role) == 4
        assert send(client, practice.BREAKTHROUGH_CHARGE, 17, 0)[practice.BREAKTHROUGH_UPDATE] == state(17, 1, 100)
        check_rejected(client, practice.BREAKTHROUGH_CHARGE, 17, 0)
        for stage in (17, 19):
            if stage == 19:
                assert send(client, practice.BREAKTHROUGH_OPEN, 19)[practice.BREAKTHROUGH_UPDATE] == state(19, 1)
                assert send(client, practice.BREAKTHROUGH_CHARGE, 19, 0)[practice.BREAKTHROUGH_UPDATE] == state(
                    19, 1, 50
                )
                assert send(client, practice.BREAKTHROUGH_CHARGE, 19, 0)[practice.BREAKTHROUGH_UPDATE] == state(
                    19, 1, 100
                )
            result = send(client, practice.BREAKTHROUGH_REQUEST, stage)
            assert result[practice.BREAKTHROUGH_UPDATE] == state(stage, 2)
            result_fields = dict(scalar_fields(result[practice.BREAKTHROUGH_RESULT]))
            assert result_fields[1] == stage and result_fields[2] == 2
            assert result_fields[4] in game.practice_breakthroughs[stage].candidate_node_ids
            granted[stage] = result_fields[4]
            for command in (practice.BREAKTHROUGH_OPEN, practice.BREAKTHROUGH_CHARGE, practice.BREAKTHROUGH_REQUEST):
                check_rejected(client, command, stage)
        assert quantity(web, role) == 1
        verify_balance(web, game, role, 242)

    with serve() as (web, game), case.connect(game, case.ticket(web, TEST_KEY)[1]) as client:
        packets, _ = select(client, role)
        assert packets[practice.BREAKTHROUGH_SYNC] == state(17, 2) + state(19, 2)
        restored_ranks = {
            fields[1]: fields[2]
            for tag, body in scalar_fields(packets[practice.SYNC_PRACTICE])
            if tag == 1
            for fields in [dict(scalar_fields(body))]
        }
        assert restored_ranks == expected_ranks
        assert quantity(web, role) == 1
        verify_balance(web, game, role, 242)
        assert game.role("local", role)["max_hp"] == before["max_hp"] + 15
        wire_after = dict(scalar_fields(dict(scalar_fields(send(client, 12356)[10333]))[1]))
        assert wire_after[7] == wire_before[7] + 15
        assert (wire_after[67], wire_after[68]) == (38, 38)
        assert game.physical_attack_report(role)["effective"] == (38, 38)
        assert game.cultivation_level(role) == (11 if campaign else 0)
        assert game.role_live_attributes(game.role("local", role)).get(43) == (11 if campaign else None)
        assert game.practice_xiu_zhen is None and game.cultivation_mission is None
        assert game.practice[5021].bonus_for_rank(1) == {"physical_attack_max": 15}
        assert game.practice[5022].bonus_for_rank(1) == {"physical_attack_min": 15}
        for stage in (17, 19):
            for command in (practice.BREAKTHROUGH_OPEN, practice.BREAKTHROUGH_CHARGE, practice.BREAKTHROUGH_REQUEST):
                check_rejected(client, command, stage)
        for mission in (2273, 2274, 4212) if campaign else (2273, 4212):
            assert dict(scalar_fields(send(client, 12895, mission)[12550])) == {1: mission, 2: 0}
            with web.transaction() as db:
                assert missions.mission_stage(db, role, mission) == missions.TURNED_IN
        assert quantity(web, role) == 1
        verify_balance(web, game, role, 242)
        with web.transaction() as db:
            rows = db.execute(
                select_rows(Breakthrough.stage, Breakthrough.node_id)
                .where(Breakthrough.character_id == role)
                .order_by(Breakthrough.stage)
            )
            receipts = [tuple(row) for row in rows]
        assert receipts == sorted(granted.items())

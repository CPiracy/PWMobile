"""Exercise optional request refusal diagnostics without logging input data."""

import json
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from pwm.api.local_world import LocalWorldServer
from pwm.config.world import game_options, option_parser
from pwm.db.missions import ACCEPTED, COMPLETED, mission_stage
from pwm.events import RequestDiagnostics
from pwm.game.global_game import (
    BUY_MARKET_ITEM,
    GET_MARKET,
    MISSION_ACCEPT,
    MISSION_ACCEPT_RESULT,
    OPEN_MARKET,
    VISIT_MARKET,
    AcceptMissionResult,
    GameHandler,
    GlobalGameServer,
    Scene,
)
from pwm.protocol.catalog import command_type
from pwm.protocol.global_wire import transform
from pwm.protocol.messages import message_type


@pytest.mark.parametrize("enabled", [False, True])
def test_request_refusals(tmp_path, monkeypatch, enabled):
    """Report only stable operation and refusal details across multiple sessions."""
    events = Mock()
    monkeypatch.setattr("pwm.events.record", events)
    now = Mock(return_value=100)
    monkeypatch.setattr("pwm.events.monotonic", now, raising=False)

    quest = {
        "scene_class": 41,
        "mission_id": 701,
        "npc": {"data_id": 602, "position": [0, 0, 0], "radius": 1},
        "action": {"position": [3, 0, 0], "radius": 0.5},
        "experience": 7,
    }
    with (
        LocalWorldServer(tmp_path / "world.db", port=0, allow_registration=True) as world,
        GlobalGameServer(
            world, 0, Scene(41, (0, 0, 0)), send_mask=b"x", request_diagnostics=enabled, quest=quest
        ) as game,
    ):
        for index in range(2):
            handler = object.__new__(GameHandler)
            handler.server = game
            handler.scene = game.scene
            handler.scene_acknowledged = True
            handler.role_id = 1
            handler.unavailable_commands = set()
            handler.nonce = 123
            handler.reply = Mock()
            request = message_type("AcceptMission")(mission_id=7654321).SerializeToString()
            handler.dispatch(MISSION_ACCEPT, transform(request, handler.nonce))
            handler.reply.assert_called_once_with(
                MISSION_ACCEPT_RESULT, AcceptMissionResult(result=0).SerializeToString()
            )
            handler.dispatch(12537, transform(b"", handler.nonce))
            handler.dispatch(65000 + index, transform(b"private account token", handler.nonce))
            handler.dispatch(MISSION_ACCEPT, transform(b"\xff", handler.nonce))
            market_request = command_type(GET_MARKET)(f1=12345).SerializeToString()
            handler.dispatch(GET_MARKET, transform(market_request, handler.nonce))

        expected = [
            call(
                "game_request_rejected",
                operation="mission_accept",
                result="rejected",
                reason="mission_not_found",
                transition="unchanged",
            ),
            call("game_request_rejected", operation="stuck", result="rejected", reason="unsupported_command"),
            call("game_request_rejected", operation="unknown", result="rejected", reason="unsupported_command"),
            call(
                "game_request_rejected",
                operation="mission_accept",
                result="rejected",
                reason="invalid_request",
                transition="unchanged",
            ),
            call("game_request_rejected", operation="get_market", result="rejected", reason="profile_disabled"),
        ]
        assert events.call_args_list == (expected if enabled else [])

        now.return_value = 161
        handler.mission_request(MISSION_ACCEPT, request)
        summary = call("game_unsupported_commands", counts={12537: 2, 65000: 1, 65001: 1}, overflow=0)
        assert events.call_args_list == (expected + [summary] + expected[:1] if enabled else [])


def test_unsupported_command_counts(monkeypatch):
    """Count repeated unsupported command numbers without disclosing any fields."""
    events = Mock()
    monkeypatch.setattr("pwm.events.record", events)
    now = Mock(return_value=100)
    monkeypatch.setattr("pwm.events.monotonic", now)
    diagnostics = RequestDiagnostics()
    for number in [10750, 10750, *range(20000, 20022), 10750]:
        diagnostics.report("unknown", "rejected", reason="unsupported_command", unsupported=number)
    for number in range(25):
        diagnostics.report(f"command_{number}", "rejected", reason="invalid_request")
    diagnostics.flush_due()
    assert events.call_count == 19
    now.return_value = 160
    diagnostics.flush_due()
    diagnostics.flush_due()
    assert events.call_count == 20
    events.assert_called_with(
        "game_unsupported_commands", counts={10750: 3, **dict.fromkeys(range(20000, 20019), 1)}, overflow=3
    )


def test_request_diagnostics_global_limit(monkeypatch):
    """Bound even a stream of distinct rejected operations within a window."""
    events = Mock()
    monkeypatch.setattr("pwm.events.record", events)
    now = Mock(return_value=100)
    monkeypatch.setattr("pwm.events.monotonic", now)
    diagnostics = RequestDiagnostics()
    for number in range(25):
        diagnostics.report(f"command_{number}", "rejected", reason="invalid_request")
    assert events.call_count == 20
    now.return_value = 160
    diagnostics.report("command_24", "rejected", reason="invalid_request")
    assert events.call_count == 21


@pytest.mark.parametrize("enabled", [False, True])
def test_request_diagnostics_option(tmp_path, enabled):
    """Allow operators to enable diagnostics explicitly in listener options."""
    scene = tmp_path / "scene.json"
    scene.write_text('{"class_id": 11, "spawn": [1, 2, 3]}', encoding="utf-8")
    mask = tmp_path / "mask"
    mask.write_bytes(b"x")
    parser = option_parser(database=tmp_path / "world.db", game_port=0)
    args = parser.parse_args(
        ["--game-scene", str(scene), "--game-send-mask-file", str(mask)]
        + (["--game-request-diagnostics"] if enabled else [])
    )
    assert game_options(args)[1].get("request_diagnostics", False) is enabled


@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("complete_on_accept", [False, True])
def test_mission_acceptance_transition(tmp_path, capsys, monkeypatch, enabled, complete_on_accept):
    """Diagnose actual committed state changes without personal or request data."""
    monkeypatch.setattr("pwm.events.monotonic", lambda: 100)
    quest = {
        "scene_class": 41,
        "mission_id": 701,
        "npc": {"data_id": 602, "position": [0, 0, 0], "radius": 1},
        "action": {"position": [3, 0, 0], "radius": 0.5},
        "experience": 7,
    }
    if complete_on_accept:
        quest["action"] = {"complete_on_accept": True}
    stage = COMPLETED if complete_on_accept else ACCEPTED
    account = "private-account"
    with (
        LocalWorldServer(tmp_path / "world.db", port=0, accounts={account: "x" * 32}) as world,
        GlobalGameServer(
            world, 0, Scene(41, (0, 0, 0)), send_mask=b"x", request_diagnostics=enabled, quest=quest
        ) as game,
    ):
        for name in ("PrivateOne", "PrivateTwo"):
            role = game.create_role(account, name, {2: 0, 3: 1}, [])
            handler = object.__new__(GameHandler)
            handler.server = game
            handler.account = world.accounts[account]
            handler.scene = game.scene
            handler.position = game.scene.spawn
            handler.scene_acknowledged = True
            handler.role_id = role["id"]
            handler.nonce = 123
            handler.reply = Mock()
            request = message_type("AcceptMission")(mission_id=quest["mission_id"]).SerializeToString()
            missing = message_type("AcceptMission")(mission_id=7654321).SerializeToString()
            with world.transaction() as database:
                assert mission_stage(database, handler.role_id, quest["mission_id"]) is None
            handler.mission_request(MISSION_ACCEPT, request)
            assert AcceptMissionResult.FromString(handler.reply.call_args_list[0].args[1]).result == 1
            with world.transaction() as database:
                assert mission_stage(database, handler.role_id, quest["mission_id"]) == stage
            handler.mission_request(MISSION_ACCEPT, request)
            assert AcceptMissionResult.FromString(handler.reply.call_args.args[1]).result == 0
            handler.mission_request(MISSION_ACCEPT, missing)
            assert AcceptMissionResult.FromString(handler.reply.call_args.args[1]).result == 0
            with world.transaction() as database:
                assert mission_stage(database, handler.role_id, quest["mission_id"]) == stage
                assert mission_stage(database, handler.role_id, 7654321) is None

    emitted = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    diagnostics = [
        {k: v for k, v in event.items() if k != "time"}
        for event in emitted
        if event["event"].startswith("game_request_")
    ]
    legacy = [event for event in emitted if event["event"] == "game_mission_accepted"]
    if enabled:
        assert diagnostics == [
            {
                "event": "game_request_accepted",
                "operation": "mission_accept",
                "result": "accepted",
                "transition": "absent_to_completed" if complete_on_accept else "absent_to_accepted",
            },
            {
                "event": "game_request_rejected",
                "operation": "mission_accept",
                "result": "rejected",
                "reason": "mission_not_available",
                "transition": "unchanged",
            },
            {
                "event": "game_request_rejected",
                "operation": "mission_accept",
                "result": "rejected",
                "reason": "mission_not_found",
                "transition": "unchanged",
            },
        ]
    else:
        assert diagnostics == []
    assert len(legacy) == 2


@pytest.mark.parametrize(
    ("request_args", "market_scene", "open_now", "distance", "reason"),
    [
        (None, 1, True, 0, "invalid_request"),
        ((1,), 2, True, 0, "wrong_scene"),
        ((1,), 1, False, 0, "market_closed"),
        ((1,), 1, True, 3, "out_of_range"),
    ],
)
def test_market_access_diagnostics(monkeypatch, request_args, market_scene, open_now, distance, reason):
    """Distinguish closed, remote and malformed market requests without replying."""
    events = Mock()
    monkeypatch.setattr("pwm.events.record", events)
    handler = GameHandler.__new__(GameHandler)
    handler.server = SimpleNamespace(
        request_diagnostics=RequestDiagnostics(),
        world=SimpleNamespace(clock=lambda: 100),
        market=SimpleNamespace(scene_class=market_scene, is_open=lambda now: open_now),
    )
    handler.scene = Scene(1, (0, 0, 0))
    handler.position = (distance, 0, 0)
    handler.reply = Mock()
    handler.trade_at_market(GET_MARKET, request_args)
    handler.reply.assert_not_called()
    events.assert_called_once_with("game_request_rejected", operation="get_market", result="rejected", reason=reason)


@pytest.mark.parametrize(
    ("command", "operation", "reason"),
    [
        (VISIT_MARKET, "visit_market", "stall_unavailable"),
        (OPEN_MARKET, "open_market", "seller_quota_missing"),
        (BUY_MARKET_ITEM, "buy_market_item", "transaction_rejected"),
    ],
)
def test_market_refusal_after_access(monkeypatch, command, operation, reason):
    """Report refused market operations without exposing the request or changing replies."""
    events = Mock()
    monkeypatch.setattr("pwm.events.record", events)
    monkeypatch.setattr("pwm.game.global_game.open_owner", lambda database, market_id: None)
    monkeypatch.setattr("pwm.game.global_game.purchase_market_item", lambda *args, is_open: (None, None))
    handler = GameHandler.__new__(GameHandler)
    handler.role_id = 42
    handler.position = (1, 0, 0)
    npc = SimpleNamespace(data_id=5, position=handler.position)
    handler.scene = SimpleNamespace(class_id=1, spawn=handler.position, npcs=[npc])
    handler.server = SimpleNamespace(
        request_diagnostics=RequestDiagnostics(),
        world=SimpleNamespace(transaction=nullcontext, account_store=None, clock=lambda: 100),
        market=SimpleNamespace(
            scene_class=1, is_open=lambda now: True, npc_data_id=5, radius=2, seller_quotas={}, catalog={}
        ),
    )
    handler.reply = Mock()
    handler.trade_at_market(command, (12345,))
    handler.reply.assert_not_called()
    events.assert_called_once_with("game_request_rejected", operation=operation, result="rejected", reason=reason)


@pytest.mark.parametrize(
    ("ready", "scene", "distance", "reason"),
    [
        (False, 41, 0, "scene_not_ready"),
        (True, 42, 0, "wrong_scene"),
        (True, 41, 0.99, "out_of_range"),
    ],
)
def test_mission_access_refusal(monkeypatch, ready, scene, distance, reason):
    """Distinguish scene readiness and distance without changing mission state."""
    from pwm.game.global_missions import parse_missions

    events = Mock()
    monkeypatch.setattr("pwm.events.record", events)
    handler = object.__new__(GameHandler)
    handler.scene_acknowledged = ready
    handler.scene = Scene(scene, (0, 0, 0))
    handler.position = (distance, 0, 0)
    handler.reply = Mock()
    quest = {
        "scene_class": 41,
        "mission_id": 701,
        "npc": {"data_id": 602, "position": [0, 0, 0], "radius": 0.5},
        "action": {"complete_on_accept": True},
    }
    handler.server = SimpleNamespace(
        request_diagnostics=RequestDiagnostics(), missions=parse_missions(quest), change_mission=Mock()
    )
    handler.mission_request(MISSION_ACCEPT, message_type("AcceptMission")(mission_id=701).SerializeToString())
    handler.server.change_mission.assert_not_called()
    handler.reply.assert_called_once_with(MISSION_ACCEPT_RESULT, AcceptMissionResult(result=0).SerializeToString())
    events.assert_called_once_with(
        "game_request_rejected",
        operation="mission_accept",
        result="rejected",
        reason=reason,
        transition="unchanged",
        **({"distance": 0.99, "radius": 0.5} if reason == "out_of_range" else {}),
    )


@pytest.mark.parametrize("enabled", [False, True])
def test_paused_sale_diagnostics(enabled, monkeypatch):
    """Explain ignored catalog and order requests without publishing private fields."""
    from pwm.game import global_limit_shop

    events = Mock()
    monkeypatch.setattr("pwm.events.record", events)
    handler = object.__new__(GameHandler)
    handler.server = SimpleNamespace(
        auto_probe_role_id=None, limit_shop=None, request_diagnostics=RequestDiagnostics() if enabled else None
    )
    handler.role_id = 1234567
    handler.role_selection_pending = False
    handler.scene_acknowledged = True
    handler.nonce = 123
    handler.store_trade_sequence = None
    handler.reply = Mock()
    for seq in (11, 12):
        handler.dispatch(global_limit_shop.REQUEST, b"", sequence=seq)
        handler.trade_at_store(global_limit_shop.BUY, b"private order", seq)
    expected = [
        call("game_request_rejected", operation=operation, result="rejected", reason="profile_disabled")
        for operation in ("list_limit_shop", "buy_limit_shop")
    ]
    assert events.call_args_list == (expected if enabled else [])
    assert handler.store_trade_sequence is None
    handler.reply.assert_not_called()


@pytest.mark.parametrize("ready", [True, False])
def test_sale_catalog_outcome_tracks_synchronization(ready):
    """Report a catalog reply only when the scene can receive it."""
    from pwm.game import global_limit_shop

    handler = object.__new__(GameHandler)
    log = Mock()
    handler.server = SimpleNamespace(auto_probe_role_id=None, limit_shop=object(), request_diagnostics=log)
    handler.role_id = 1
    handler.role_selection_pending = False
    handler.scene_acknowledged = ready
    handler.nonce = 123
    handler.sync_limit_shop = Mock()
    handler.dispatch(global_limit_shop.REQUEST, b"")
    if ready:
        handler.sync_limit_shop.assert_called_once_with()
        log.report.assert_called_once_with("list_limit_shop", "accepted", transition="catalog_sent")
    else:
        handler.sync_limit_shop.assert_not_called()
        log.report.assert_called_once_with(
            "list_limit_shop", "rejected", reason="scene_not_ready", transition=None, unsupported=None
        )


@pytest.mark.parametrize("accepted", [False, True])
def test_sale_order_diagnostics_follow_commit(monkeypatch, accepted):
    """Report the final order outcome without disclosing any purchase data."""
    events = Mock()
    monkeypatch.setattr("pwm.events.record", events)
    monkeypatch.setattr("pwm.game.global_game.owned_role", Mock(return_value={"id": 1, "level": 44}))
    trade = SimpleNamespace(bag_slots=(), currency=4, balance=247)
    shop = Mock()
    shop.buy.return_value = (trade, b"private order") if accepted else None
    shop.ordinary_status.return_value = True
    shop.offers = {}
    handler = object.__new__(GameHandler)
    handler.ordinary_shop_open = True
    handler.account = SimpleNamespace(id=1)
    handler.role_id = 1
    handler.item_delivery = Mock(return_value=SimpleNamespace(letters=[]))
    handler.reply = Mock()
    handler.send_lock = nullcontext()
    handler.write_reply = Mock()
    handler.publish_wallet = Mock()
    handler.publish_bag_slots = Mock()
    world = SimpleNamespace(transaction=Mock(return_value=nullcontext()), clock=lambda: 0)
    handler.server = SimpleNamespace(request_diagnostics=RequestDiagnostics(), world=world, limit_shop=shop, bag=None)
    handler.buy_at_limit_shop(b"private order")
    if accepted:
        handler.publish_wallet.assert_called_once_with({4: 247})
        shop.ordinary_status.assert_called_once_with(0, 44)
        handler.write_reply.assert_called_once_with(10158, b"private order")
        events.assert_called_once_with(
            "game_request_accepted", operation="buy_limit_shop", result="accepted", transition="purchase_committed"
        )
    else:
        handler.publish_wallet.assert_not_called()
        handler.write_reply.assert_not_called()
        handler.reply.assert_not_called()
        events.assert_called_once_with(
            "game_request_rejected", operation="buy_limit_shop", result="rejected", reason="transaction_rejected"
        )


@pytest.mark.parametrize(
    "case, reason",
    [
        ("malformed", "invalid_request"),
        ("disabled", "profile_disabled"),
        ("other_target", "unsupported_target"),
        ("no_role", "role_unavailable"),
        ("refused", "transaction_rejected"),
        ("rollback", "storage_error"),
        ("accepted", None),
    ],
)
def test_coin_exchange_diagnostics(monkeypatch, case, reason):
    """Report only the outcome of an exchange while preserving wallet notifications."""
    from contextlib import contextmanager

    from pwm.db.errors import OperationalError
    from pwm.game import global_currency_exchange as exchange
    from pwm.game.global_game import SILVER_COIN

    events = Mock()
    monkeypatch.setattr("pwm.events.record", events)
    monkeypatch.setattr("pwm.game.global_game.owned_role", lambda *_: None if case == "no_role" else object())
    target = SILVER_COIN + 1 if case == "other_target" else SILVER_COIN
    request = None if case == "malformed" else (1, target, 7654321, 23)
    monkeypatch.setattr(exchange, "request_fields", Mock(return_value=request))
    balances = {SILVER_COIN: 199, 1: 25}
    settle = Mock(return_value=balances if case in ("accepted", "rollback") else None)

    @contextmanager
    def transaction(*, write):
        """Fail on commit to exercise rollback after a successful settlement."""
        assert write
        yield None
        if case == "rollback":
            raise OperationalError("private detail")

    handler = object.__new__(GameHandler)
    handler.server = SimpleNamespace(
        request_diagnostics=RequestDiagnostics(),
        currency_exchange=None if case == "disabled" else SimpleNamespace(settle=settle, targets={SILVER_COIN}),
        world=SimpleNamespace(transaction=transaction),
        wallet_defaults={},
    )
    handler.account = SimpleNamespace(id=1)
    handler.role_id = 1
    handler.publish_wallet = Mock()
    handler.reply = Mock()
    handler.exchange_coins(b"private exchange")
    assert settle.call_count == int(case in ("accepted", "refused", "rollback"))
    if case == "malformed":
        handler.reply.assert_not_called()
    else:
        handler.reply.assert_called_once_with(exchange.RESULT, command_type(exchange.RESULT)(f1=reason is None, f2=23))
    if reason is None:
        handler.publish_wallet.assert_called_once_with(balances)
        events.assert_called_once_with(
            "game_request_accepted", operation="exchange_coins", result="accepted", transition="wallet_committed"
        )
    else:
        handler.publish_wallet.assert_not_called()
        events.assert_called_once_with(
            "game_request_rejected", operation="exchange_coins", result="rejected", reason=reason
        )


@pytest.mark.parametrize(
    "target, reason",
    [(None, "invalid_request"), (702, "mission_not_found"), (701, "mission_not_available"), (703, "wrong_scene")],
)
def test_mission_interaction_rejects_before_distance_check(monkeypatch, target, reason):
    """Report input and scene failures separately from a contact miss."""
    from pwm.game.global_missions import MissionArea, MissionProfile, mission_target_state

    events = Mock()
    monkeypatch.setattr("pwm.events.record", events)
    handler = object.__new__(GameHandler)
    handler.scene = Scene(41, (0, 0, 0))
    handler.server = SimpleNamespace(
        request_diagnostics=RequestDiagnostics(),
        copy_event_quests={},
        missions={
            701: MissionProfile(41, 701, None, None, MissionArea((1, 0, 0), 0.5), 1, None),
            703: MissionProfile(42, 703, None, None, MissionArea((1, 0, 0), 0.5), 1, None, requires_interaction=True),
        },
    )
    handler.complete_mission_interaction(b"" if target is None else mission_target_state(target, COMPLETED))
    events.assert_called_once_with(
        "game_request_rejected", operation="mission_interaction", result="rejected", reason=reason
    )

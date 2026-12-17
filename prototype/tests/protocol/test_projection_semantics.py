"""Cross-check local game semantics with independently named and numeric models."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from pwm.game import global_inventory as bag
from pwm.game import global_missions as missions
from pwm.game import global_shop as shop
from pwm.game.global_game import GameHandler, login_roles
from pwm.protocol.catalog import command_type, request
from pwm.protocol.global_wire import transform
from pwm.protocol.messages import message_type
from pwm.protocol.roles import created_role, game_ticket, role_request


def test_local_login_projection_and_two_role_snapshot():
    """Read the ticket only from field six and preserve parallel role lists in the login response."""
    login = command_type(10002)(f1=0, f6="offline-example", f7="optional")
    assert game_ticket(login.SerializeToString()) == b"offline-example"
    assert game_ticket(command_type(10002)(f7="optional").SerializeToString()) is None
    roles = [
        dict(id=19, name="Тест", profession=3, level=22, sex=0, hair=8, face=4, body=6, appearance=b""),
        dict(id=2**40, name="Example", profession=2, level=1, sex=1, hair=0, face=1, body=2, appearance=b""),
    ]
    reply = command_type(10003).FromString(login_roles(roles))
    assert reply.HasField("f1") and reply.f1 == 0
    assert list(reply.f6) == [19, 2**40]
    assert list(reply.f7) == ["Тест", "Example"]
    assert list(reply.f8) == [3, 2]
    assert list(reply.f9) == [22, 1]
    assert list(reply.f10) == [0, 1]
    assert len(reply.f21) == len(reply.f22) == 2
    assert reply.f38


def test_role_creation_preserves_visual_order_and_explicit_zero():
    """Preserve explicit zeroes, repeated appearance values and a wide role ID across creation."""
    model = command_type(10004)(f1="Тест", f2=0, f3=2, f4=27, f5=0, f6=14, f7=[5, 5, 0, 2**32 - 1])
    name, fields, looks = role_request(model.SerializeToString())
    assert (name, fields, looks) == ("Тест", {2: 0, 3: 2, 4: 27, 5: 0, 6: 14}, [5, 5, 0, 2**32 - 1])
    result = created_role({"name": name, "id": 2**40}, fields, looks)
    assert command_type(10005).FromString(result) == command_type(10005)(
        f1=0, f2=name, f3=0, f4=2, f5=2**40, f6=27, f7=0, f8=14, f10=looks
    )


@pytest.mark.parametrize("number", [11257, 12895, 12918, 11385])
def test_quest_id_crosses_both_schemas(number):
    """Pass a single mission ID from the numeric model to the named reader and reject duplicates.

    Args:
        number: Accept, commit, abandon or special-operation command.
    """
    body = command_type(number)(f1=1977).SerializeToString()
    assert missions.requested_mission_id(body, number) == 1977
    assert missions.requested_mission_id(body + body, number) is None


def test_explicit_mission_target_and_progress():
    """Distinguish target index zero from an absent index and retain zero indices in progress replies."""
    state = command_type(12040)(f1=916, f2=0, f3=2)
    assert missions.interaction_mission_id(state.SerializeToString()) == 916
    state.ClearField("f2")
    assert missions.interaction_mission_id(state.SerializeToString()) is None
    assert command_type(11827).FromString(missions.mission_target_state(916, 2)) == command_type(11827)(
        f1=916, f2=0, f3=2
    )
    assert command_type(11525).FromString(missions.mission_parameter(916, 9)) == command_type(11525)(
        f1=916, f2=0, f3=0, f4=9
    )


@pytest.mark.parametrize("number", [10310, 12172])
def test_stack_id_keeps_high_bits_and_rejects_out_of_storage_range(number):
    """Preserve a wide stack ID while rejecting values beyond signed storage capacity.

    Args:
        number: Inventory action selecting a stack by ID.
    """
    assert bag.stack_request_guid(command_type(number)(f1=2**48 + 7).SerializeToString()) == 2**48 + 7
    assert bag.stack_request_guid(command_type(number)(f1=2**63).SerializeToString()) is None


def test_bag_sort_selection_and_item_use():
    """Reject repeated bag selections and item use with the unsupported flag enabled."""
    choice = command_type(10562)(f1=0, f2=1, f3=[2, 1], f4=-1)
    assert bag.backpack_sort_request(choice.SerializeToString()) == ({1, 2}, False)
    choice.f3.append(2)
    assert bag.backpack_sort_request(choice.SerializeToString()) is None
    selected = command_type(10894)(f1=0, f2=2**48 + 7, f3=2, f4=False)
    assert bag.item_use_arguments(selected.SerializeToString()) == (2**48 + 7, 2)
    selected.f4 = True
    assert bag.item_use_arguments(selected.SerializeToString()) is None


@pytest.mark.parametrize(
    "number,projection,fields,expected",
    [
        (12131, "StaticShopBuy", dict(shop_id=37, offer_index=0, quantity=99), (37, 0, 99)),
        (11596, "StaticShopSell", dict(pack=0, item_guid=2**48 + 7), (0, 2**48 + 7)),
        (12393, "StaticShopBuyback", dict(shop_id=37, item_guid=2**48 + 7), (37, 2**48 + 7)),
        (10668, "ExchangeBuy", dict(offer_id=14, quantity=5), (14, 5)),
    ],
)
def test_shop_request_projection(number, projection, fields, expected):
    """Check named shop arguments against numeric decoding and reject an absent first field.

    Args:
        number: Shop or exchange command number.
        projection: Named request type used to construct the input.
        fields: Values for the selected request, including explicit zeroes.
        expected: Ordered arguments required by the shop handler.
    """
    body = message_type(projection)(**fields).SerializeToString()
    model = request(number, body, strict=True)
    assert tuple(value for _, value in model.ListFields()) == expected
    assert shop.shop_arguments(number, model.SerializeToString()) == expected
    model.ClearField("f1")
    assert shop.shop_arguments(number, model.SerializeToString()) is None


@pytest.mark.parametrize(
    "number,fields", [(10361, {"f1": 0}), (11600, {"f1": 0}), (12802, {"f1": 16, "f2": 0}), (11646, {})]
)
def test_ranking_and_guild_dispatch(number, fields):
    """Send rankings to the typed publisher and guild signup only to its own handler.

    Args:
        number: Ranking or guild command number.
        fields: Numeric model fields, empty for the guild request.
    """
    handler = SimpleNamespace(
        nonce=7,
        role_id=17,
        server=SimpleNamespace(scene_players=True, auto_probe_role_id=None),
        scene_acknowledged=True,
        role_selection_pending=False,
    )
    model = command_type(number)(**fields)
    body = model.SerializeToString()
    with (
        patch("pwm.game.global_league_ranking.publish") as ranking,
        patch("pwm.game.global_guild_signup.handle") as guild,
    ):
        GameHandler.dispatch(handler, number, transform(body, handler.nonce))
    if number == 11646:
        guild.assert_called_once_with(handler.server, handler, number, body)
        ranking.assert_not_called()
    else:
        ranking.assert_called_once_with(handler, number, body, decoded=model)
        guild.assert_not_called()


@pytest.mark.parametrize("timestamps", [None, 0, 2**40])
def test_optional_snapshot_metadata_survives_both_models(timestamps):
    """Distinguish omitted metadata, explicit zeroes and wide recorded values.

    Args:
        timestamps: Synthetic item and quest time, omitted for the minimal lab reply.
    """
    stamp = {} if timestamps is None else {"create_time": timestamps}
    source = message_type("ItemUpdate")(pack_type=0, pack_index=6, item=dict(data_id=6600, stack_count=2, **stamp))
    item = command_type(10408).FromString(source.SerializeToString())
    assert item.f3.HasField("f5") == (timestamps is not None)
    if timestamps is not None:
        assert item.f3.f5 == timestamps
    assert type(source).FromString(item.SerializeToString()) == source

    details = {} if timestamps is None else {"flag": 0, "accept_time": timestamps, "player_guid": 2**44 + 19}
    snapshot = message_type("MissionSyncList")(
        missions=[dict(mission_id=321, target_count=1, targets=[dict(state=1, parameters=[4, 0, 2, 0, 4])], **details)],
        done_flag=[0] * 256,
    )
    sync = command_type(11306).FromString(snapshot.SerializeToString())
    row = sync.f1[0]
    assert list(row.f3[0].f2) == [4, 0, 2, 0, 4]
    assert list(sync.f2) == [0] * 256
    for field in ("f4", "f5", "f6"):
        assert row.HasField(field) == (timestamps is not None)
    if timestamps is not None:
        assert (row.f4, row.f5, row.f6) == (0, timestamps, 2**44 + 19)
    assert type(snapshot).FromString(sync.SerializeToString()) == snapshot

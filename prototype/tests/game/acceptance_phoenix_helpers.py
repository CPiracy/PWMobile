"""Exercise the two-window Phoenix Vale route on the prepared v0.1 roster."""

import os
import secrets
from contextlib import ExitStack, closing
from pathlib import Path
from sqlite3 import connect
from time import monotonic, sleep
from types import SimpleNamespace

import pytest
import test_global_game as fixture
from acceptance_profile import load_profile, serve_profile
from acceptance_roster import ACCOUNTS
from acceptance_trade import exchange
from loopback_client import SERVER_MASK, integer
from protocol.fixture_fields import scalar_fields

from pwm.db import visits
from pwm.db.party import members, party_for
from pwm.game import global_party, global_phoenix
from pwm.protocol.catalog import command_type

CASE = fixture.GlobalGameTest()


@pytest.fixture
def prepared_roster(tmp_path):
    """Copy the prepared SQLite through a read-only source handle."""
    source = Path(os.environ["PWM_PHOENIX_ACCEPTANCE_DB"]).resolve(strict=True)
    copy = tmp_path / "phoenix-windows.sqlite3"
    with closing(connect(f"{source.as_uri()}?mode=ro", uri=True)) as original, closing(connect(copy)) as database:
        original.backup(database)
    return copy


def wait_for(check):
    """Observe asynchronous TCP effects within one bounded wait."""
    deadline = monotonic() + 10
    while not (state := check()):
        if monotonic() >= deadline:
            pytest.fail("Expected Phoenix participant state was not reached")
        sleep(0.01)
    return state


def current_rooms(web, rosters):
    """Read both room assignments once every member has an active visit."""
    with web.transaction() as database:
        groups = [tuple(visits.current(database, role) for role in roster) for roster in rosters]
    if all(all(group) for group in groups):
        return [tuple(visit["instance"] for visit in group) for group in groups]


def open_leader(stack, web, game, account, key, role, expected):
    """Stand in for one human leader on the existing native test client."""
    ticket = CASE.ticket(web, key)[1]
    client = stack.enter_context(CASE.connect(game, ticket, send_mask=game.send_mask))
    assert CASE.take(client, 10003)[1] == 0
    packets = exchange(client, 11271, integer(1, role))
    assignment = dict(scalar_fields(dict(packets)[10954]))
    assert (assignment[1], assignment[2]) == expected
    exchange(client, 10276, integer(1, 1))
    assert game.active_handler(web.configured_accounts[account], role) is not None
    return client


def confirmed_rosters(web, rosters):
    """Require both rosters to settle before the operator presses Ready."""
    with web.transaction() as database:
        return all(
            (party := party_for(database, roster[0]))
            and {row["id"] for row in members(database, party["id"])} == set(roster)
            for roster in rosters
        )


@pytest.mark.parametrize(
    ("scene", "destination", "members", "states", "confirmed", "answer"),
    [
        (6, 43, [8, 9, 10], [1, 0, 0], True, True),
        (43, 43, [8, 9, 10], [1, 0, 0], True, False),
        (6, 212, [8, 9, 10], [1, 0, 0], True, False),
        (6, 43, [8, 9, 13], [1, 0, 0], True, False),
        (6, 43, [8, 9, 10], [0, 0, 0], True, False),
        (6, 43, [8, 9, 10], [1, 0, 4], True, False),
        (6, 43, [8, 9, 10], [1, 1, 0], True, False),
        (6, 43, [8, 9, 10], [1, 0], True, False),
        (6, 43, [8, 9, 10], [1, 0, 0], False, False),
    ],
)
def test_ready_requires_the_exact_confirmed_roster(monkeypatch, scene, destination, members, states, confirmed, answer):
    """Reject other events, foreign members, stale checks and unverified teams."""
    import phoenix_helpers as helpers

    opcode = global_phoenix.VIEW
    body = command_type(opcode)(f1=members, f2=states, f3=destination).SerializeToString()
    replies = []
    stream = iter(((opcode, body), None))
    peer = SimpleNamespace(receive=lambda: next(stream), send=lambda *packet: replies.append(packet))
    monkeypatch.setattr(helpers, "_own_party", lambda *_: confirmed)
    helpers._watch(
        None, peer, (6, 1), (scene, 1), {6, 43, 212}, ("second", "local", {8, 9, 10}), {"second": 9, "local": 8}
    )
    assert replies == ([(global_phoenix.ANSWER, global_phoenix.OPEN_PAYLOAD)] if answer else [])


def test_four_helpers_follow_only_two_prepared_leaders_across_restart(prepared_roster):
    """Cover isolation, protected accounts and persistent visits using a nondefault response mask."""
    from phoenix_helpers import ROSTERS, phoenix_helpers

    profile = load_profile()
    keys = {account: secrets.token_urlsafe(32) for account in ACCOUNTS}
    helper_keys = {account: keys[account] for account in ("second", "third", "fifth", "sixth")}
    mask = profile[3]["send_mask"]
    assert mask != SERVER_MASK
    with serve_profile(profile, prepared_roster, keys, send_mask=mask) as (web, game), ExitStack() as leaders:
        ids = {
            account: next(row["id"] for row in web.account_store.characters(account) if row["name"] == f"Phoenix{n}")
            for n, account in enumerate(ACCOUNTS, 1)
        }
        rosters = [tuple(ids[name] for name in ACCOUNTS[:3]), tuple(ids[name] for name in ACCOUNTS[3:])]
        lobby = (global_phoenix.SOURCE, game.scenes[global_phoenix.SOURCE].instance)
        open_leader(leaders, web, game, "local", keys["local"], ids["local"], lobby)
        open_leader(leaders, web, game, "fourth", keys["fourth"], ids["fourth"], lobby)
        active_before = game.active_handler(web.configured_accounts["local"], ids["local"])
        with (
            pytest.raises(ValueError, match="database"),
            phoenix_helpers(game, prepared_roster.with_suffix(".other"), helper_keys),
        ):
            pytest.fail("Unverified database should not start helpers")
        with (
            pytest.raises(ValueError, match="key"),
            phoenix_helpers(game, prepared_roster, helper_keys | {"third": keys["local"]}),
        ):
            pytest.fail("Wrong helper key should not start helpers")
        with ExitStack() as blocker:
            occupied = open_leader(blocker, web, game, "second", keys["second"], ids["second"], lobby)
            occupied_handler = game.active_handler(web.configured_accounts["second"], ids["second"])
            with pytest.raises(ValueError, match="already"), phoenix_helpers(game, prepared_roster, helper_keys):
                pytest.fail("An active player should not be displaced")
            exchange(occupied, 1)
            assert game.active_handler(web.configured_accounts["second"], ids["second"]) is occupied_handler
            assert all(web.configured_accounts[name].token == "" for name in ("third", "fifth", "sixth"))
        # Use a fresh world after the occupied-role check left a normal test grant.
        assert game.active_handler(web.configured_accounts["local"], ids["local"]) is active_before

    with serve_profile(profile, prepared_roster, keys, send_mask=mask) as (web, game), ExitStack() as leaders:
        first = open_leader(leaders, web, game, "local", keys["local"], ids["local"], lobby)
        second = open_leader(leaders, web, game, "fourth", keys["fourth"], ids["fourth"], lobby)
        with phoenix_helpers(game, prepared_roster, helper_keys) as helpers:
            assert helpers.roles == {name: ids[name] for name in helper_keys}
            exchange(second, global_party.INVITE, integer(1, ids["second"]))
            exchange(first, global_party.INVITE, integer(1, ids["fifth"]))
            for client, roster in zip((first, second), rosters, strict=True):
                for role in roster[1:]:
                    exchange(client, global_party.INVITE, integer(1, role))

            wait_for(lambda: confirmed_rosters(web, rosters))
            exchange(first, global_phoenix.OPEN, global_phoenix.OPEN_PAYLOAD)
            exchange(second, global_phoenix.OPEN, global_phoenix.OPEN_PAYLOAD)
            group_rooms = wait_for(lambda: current_rooms(web, rosters))
            assert all(len(set(group)) == 1 for group in group_rooms)
            assert group_rooms[0][0] != group_rooms[1][0]
            for client in (first, second):
                exchange(client, 10276, integer(1, 1))
            helpers.disconnect("third")
            assert web.configured_accounts["third"].game_socket is None
            assert game.active_handler(web.configured_accounts["second"], ids["second"]) is not None
            assert current_rooms(web, rosters) == group_rooms
        assert all(web.configured_accounts[account].game_socket is None for account in helper_keys)
        assert game.active_handler(web.configured_accounts["local"], ids["local"]) is not None

    changed_keys = {account: secrets.token_urlsafe(32) for account in ACCOUNTS}
    helper_keys = {account: changed_keys[account] for account in helper_keys}
    with serve_profile(profile, prepared_roster, changed_keys, send_mask=mask) as (web, game), ExitStack() as leaders:
        for account, rooms in zip(("local", "fourth"), group_rooms, strict=True):
            open_leader(leaders, web, game, account, changed_keys[account], ids[account], (43, rooms[0]))
        with phoenix_helpers(game, prepared_roster, helper_keys) as helpers:
            assert helpers.roles == {name: ids[name] for name in helper_keys}
            assert current_rooms(web, rosters) == group_rooms
            for (_, *peers), rooms in zip(ROSTERS, group_rooms, strict=True):
                for account in peers:
                    handler = game.active_handler(web.configured_accounts[account], ids[account])
                    assert (handler.scene.class_id, handler.scene.instance) == (43, rooms[0])
        assert all(web.configured_accounts[account].game_socket is None for account in helper_keys)
    print(f"Phoenix helper rooms survived restart: {group_rooms[0][0]}, {group_rooms[1][0]}")

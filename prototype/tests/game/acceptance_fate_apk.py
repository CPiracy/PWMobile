"""Prepare an unspent Fate Chart role for a separate client acceptance run."""

import test_fate_quest_rewards as fixture
from acceptance_profile import game_ticket, load_profile, serve_profile
from acceptance_trade import exchange, rows
from protocol.fixture_fields import integer, scalar_fields
from test_local_world import TEST_KEY, request

from pwm.db import roles


def prepare_fate_account(profile, database, accounts, *, owner="local", login=None):
    """Create and verify an unspent Fate role for its synthetic owner.

    Args:
        profile: Composed launch profile with the dedicated Fate pack.
        database: Disposable database shared by the two server launches.
        accounts: Temporary account keys or None for registered users.
        owner: Name of the role's owner in the diagnostic or HTTPS roster.
        login: Owner credentials if the account requires password sign-in.

    Returns:
        Character ID of the restored role with its companion deployed.
    """
    assert profile[0].model.game.fate_pack, "Mount prototype/config/acceptance/fate-pack.toml"
    case = fixture.FateQuestRewardTest()
    if login is None:
        login = accounts[owner]

    def select(client):
        """Enter Etherblade and return the native entry replies.

        Args:
            client: Loopback client for the synthetic account.

        Returns:
            Game packets acknowledged after selecting the prepared character.
        """
        case.take(client, 10003)
        selected = exchange(client, 11271, integer(1, role))
        assert rows(selected, 12354) == [{1: 0, 2: role}]
        assert rows(selected, 10954)[0][1] == 11
        return exchange(client, 10276, integer(1, 1))

    with serve_profile(profile, database, accounts) as (web, game):
        assert not game.recharge_catalog and game.test_recharges is None
        role = game.create_role(owner, "FateReady", {2: 0, 3: 1}, [])["id"]
        scene, contact = game.scenes[11], game.missions[7115].turn_in_npc
        with web.transaction(write=True) as db:
            roles.save_stats(db, role, level=259)
            assert roles.update_role_position(db, owner, role, contact.area.position, scene, scene.ground_profile)
        token, ticket = game_ticket(web, login)
        with case.connect(game, ticket) as client:
            select(client)
            objective = integer(1, 7115)
            assert rows(exchange(client, 11257, objective), 10482)
            assert len(rows(exchange(client, 12895, objective), 10408)) == 2
            path = f"/characters/{role}/fate-charms"
            status, state = request(
                web.server_port, "POST", path, token, {"action": "deploy", "position": 1, "guid": 9201}
            )
            assert status == 200 and state["companions"] == {"1": 9201}
            assert state["preset"] == 0 and not state["slots"] and not state["upgraded"]

    with serve_profile(profile, database, accounts) as (web, game):
        _, ticket = game_ticket(web, login)
        with case.connect(game, ticket) as client:
            packets = select(client)
            (preset,) = rows(packets, 10525)
            assert preset[5] == 0
            (formation,) = rows(packets, 10306)
            empty = 2**64 - 1
            assert list(scalar_fields(formation[2])) == [(1, 0), (2, 9201), (2, empty), (2, empty)]
            items = []
            for row in rows(packets, 10408):
                item = dict(scalar_fields(row[3]))
                assert row[1] == 11 and all(item.get(field, 0) == 0 for field in (6, 7, 8, 14))
                items.append((item[1], item[4]))
            assert sorted(items) == [(150000, 1), (150220, 6)]
            assert rows(exchange(client, 10792), 10289) == [{1: 0}]
            (stats,) = rows(exchange(client, 12356), 10333)
            strength = dict(scalar_fields(stats[1]))[13]
    print(f"FateReady account={owner} role={role} level=259 base_strength={strength} database={database}")
    return role


def test_prepare_fate_apk_role(tmp_path):
    """Leave a level 259 role with earned items and a deployed companion.

    Args:
        tmp_path: Disposable directory for the standalone acceptance world.
    """
    prepare_fate_account(load_profile(), tmp_path / "fate-apk.sqlite3", {"local": TEST_KEY})

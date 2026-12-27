"""Prepare a disposable role for the two-piece Fate resonance control."""

import json
from functools import partial
from pathlib import Path

import test_fate_quest_rewards as fixture
from acceptance_profile import load_profile, serve_profile
from acceptance_trade import exchange, rows
from protocol.fixture_fields import integer, scalar_fields
from test_local_world import TEST_KEY

from pwm.config.world import load_object
from pwm.db import roles
from pwm.game.global_item_data import read_selected_rows

ROLE_NAME = "ResonanceReady"
CHARMS = {"150000": "2", "150040": "3", "150041": "3"}


def resonance_profile(tmp_path):
    """Keep the extra charm definitions in a private copy of the active backpack profile.

    Args:
        tmp_path: Disposable directory for the inventory definition.

    Returns:
        Standalone server configuration and inventory definition path.
    """
    _, args, _, _ = load_profile()
    fields = ("ClassID", "SubClassID", "Color", "MinLevelRequire")
    originals = read_selected_rows(args.game_bag_data, "CommonItem", fields, CHARMS.keys())
    assert originals == {
        item: dict(zip(fields, ("21", "1", color, "239"), strict=True)) for item, color in CHARMS.items()
    }
    bag = load_object(args.game_bag, "--game-bag", encoding="utf-8")
    bag["items"].update({item: {"bound": True} for item in ("150040", "150041")})
    bag_path = tmp_path / "fate-resonance-bag.json"
    bag_path.write_text(json.dumps(bag, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    charms = Path(__file__).resolve().parents[2] / "config" / "acceptance" / "fate-resonance.toml"
    return load_profile(argv=("--game-bag", str(bag_path), "--game-fate-charms", str(charms))), bag_path


def test_prepare_fate_resonance_role(tmp_path):
    """Check the two-piece control and leave its items unspent for visual acceptance.

    Args:
        tmp_path: Private directory for the server configuration and database.
    """
    profile, bag_path = resonance_profile(tmp_path)
    assert profile[0].model.game.fate_pack, "Mount prototype/config/acceptance/fate-pack.toml"
    database = tmp_path / "fate-resonance.sqlite3"
    serve = partial(serve_profile, profile, database, {"local": TEST_KEY})
    case = fixture.FateQuestRewardTest()

    def enter(client):
        """Enter the selected role and check the isolated profile's wire switches."""
        case.take(client, 10003)
        selected = exchange(client, 11271, integer(1, role))
        assert rows(selected, 12354) == [{1: 0, 2: role}]
        (options,) = rows(selected, 12035)
        assert (options[2135], options[2136], options.get(2137, 0), options[2140]) == (1, 1, 0, 1)
        assert rows(selected, 10954)[0][1] == 11
        return exchange(client, 10276, integer(1, 1))

    def strength(client):
        """Read the attribute the Stats pane receives from the server."""
        (stats,) = rows(exchange(client, 12356), 10333)
        return dict(scalar_fields(stats[1]))[13]

    def item_state(packets):
        """Check unique Fate Pack rows and return their item fields by ID."""
        items = {}
        for row in rows(packets, 10408):
            item = dict(scalar_fields(row[3]))
            if item[1] in (150000, 150040, 150041, 150220):
                assert row[1] == 11 and item[1] not in items
                items[item[1]] = item
        return items

    def change(client, item_id, slot, *, operation=0):
        """Change a native role slot and require its GUID in the reply."""
        guid = guids[item_id]
        payload = integer(1, operation) + integer(2, guid) + integer(3, 0) + integer(4, slot)
        changed = item_state(exchange(client, 10134, payload))[item_id]
        assert (changed[2], changed.get(6, 0)) == (guid, slot + 1 if operation == 0 else 0)

    with serve() as (web, game):
        assert not game.recharge_catalog and game.test_recharges is None
        role = game.create_role("local", ROLE_NAME, {2: 0, 3: 1}, [])["id"]
        scene, contact = game.scenes[11], game.missions[7115].turn_in_npc
        with web.transaction(write=True) as db:
            roles.save_stats(db, role, level=239)
            assert roles.update_role_position(db, "local", role, contact.area.position, scene, scene.ground_profile)
        _, ticket = case.ticket(web, TEST_KEY)
        with case.connect(game, ticket) as client:
            enter(client)
            objective = integer(1, 7115)
            assert rows(exchange(client, 11257, objective), 10482)
            awarded = item_state(exchange(client, 12895, objective))
            assert set(awarded) == {150000, 150220}
            guids = {150000: awarded[150000][2]}
            for item_id in (150040, 150041):
                game.grant_item("local", role, item_id, 1)
                (packet,) = rows(case.replies(client), 10408)
                item = dict(scalar_fields(packet[3]))
                assert (packet[1], item[1], item[4]) == (11, item_id, 1)
                guids[item_id] = item[2]
            base = strength(client)
            change(client, 150041, 0)
            assert strength(client) == base + 3
            change(client, 150000, 1)
            assert strength(client) == base + 6
            change(client, 150000, 1, operation=1)
            change(client, 150040, 1)
            assert strength(client) == base + 11

    with serve() as (web, game):
        _, ticket = case.ticket(web, TEST_KEY)
        with case.connect(game, ticket) as client:
            restored = item_state(enter(client))
            assert {item: data[2] for item, data in restored.items() if item in guids} == guids
            assert (restored[150041][6], restored[150040][6]) == (1, 2)
            assert all(data.get(14, 0) == 0 for data in restored.values())
            assert restored[150220][4] == 6 and strength(client) == base + 11
            change(client, 150040, 1, operation=1)
            change(client, 150041, 0, operation=1)
            assert strength(client) == base
            assert rows(exchange(client, 10792), 10289) == [{1: 0}]

    print(f"{ROLE_NAME} account=local role={role} level=239 strength={base} database={database} bag={bag_path}")

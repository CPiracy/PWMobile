"""Verify the supported v0.1 controls together on one diagnostic roster."""

import json
import os
import secrets
from pathlib import Path

import acceptance_discard as discard
import acceptance_limit_preflight as shop
import acceptance_pneuma_formation as formation
import acceptance_roster as roster
import test_global_game as fixture
import tomlkit
from acceptance_profile import load_profile, serve_profile
from acceptance_trade import enter, rows
from prepare_group_visit_acceptance import relocate_paths
from protocol.fixture_fields import scalar_fields

from pwm.config.world import load_object
from pwm.game import global_limit_shop as limited
from pwm.game import global_phoenix as phoenix


def session_profile(directory, monkeypatch):
    """Keep the original eight layers intact when adding the two control items.

    Args:
        directory: Fresh private directory for the derived maps and inventory.
        monkeypatch: Test-local selection of the output profile.

    Returns:
        Validated nine-layer profile and its ordered launch paths.
    """
    world, combat, *support = [Path(p).resolve() for p in os.environ["PWM_ACCEPTANCE_PROFILE"].split(os.pathsep)]
    document = tomlkit.parse(world.read_text(encoding="utf-8-sig"))
    relocate_paths(document, world)
    settings = document["scenario"]
    source = Path(settings["inputs"]["bag_data"])
    bag = load_object(Path(settings["profiles"]["bag"]), "--game-bag", encoding="utf-8-sig")
    formation.add_scrolls(bag, source)
    discard.add_unbound_chest(bag, source)
    inventory = directory / "session-bag.toml"
    inventory.write_text(tomlkit.dumps(bag), encoding="utf-8")
    settings["profiles"]["bag"] = str(inventory)
    maps = directory / "session-world.toml"
    maps.write_text(tomlkit.dumps(document), encoding="utf-8")
    cards = Path(__file__).resolve().parents[2] / "config" / "acceptance" / "pneuma-formation.toml"
    layers = [maps, combat, *support, cards]
    monkeypatch.setenv("PWM_ACCEPTANCE_PROFILE", os.pathsep.join(map(str, layers)))
    profile = load_profile()
    assert profile[0].model.game.discard is None and profile[0].model.game.pneuma_formation is not None
    return profile, layers


def verify_controls(profile, database):
    """Check all six owners and the unspent controls on another server restart.

    Args:
        profile: Combined world with the additional scroll and unbound chest.
        database: Roster after preparation of all actions.
    """
    accounts = {name: secrets.token_urlsafe(32) for name in roster.ACCOUNTS}
    case = fixture.GlobalGameTest()
    with serve_profile(profile, database, accounts) as (web, game):
        owners = {name: {row["name"]: row["id"] for row in game.roles(name)} for name in accounts}
        assert sum(map(len, owners.values())) == 17
        for index, owner in enumerate(roster.ACCOUNTS, 1):
            assert f"Phoenix{index}" in owners[owner]
        card = owners["third"]["PneumaReady"]
        with enter(case, web, game, accounts["third"], card, 91) as (_, entry):
            (snapshot,) = formation.packets(entry, 11109)
            assert {c.f1: (c.f9, c.f6, c.f2) for c in snapshot.f1} == {
                key: (-1, -1, 1) for key in formation.SCROLLS.values()
            }
        vendor = owners["fourth"]["LimitShopReady"]
        with enter(case, web, game, accounts["fourth"], vendor, shop.SCENE) as (_, entry):
            offers = shop.catalogue(entry, limited.SYNC)
            assert list(offers.f7) == [3, 1, 1]
        control = owners["sixth"]["DiscardReady"]
        with enter(case, web, game, accounts["sixth"], control, 592) as (_, entry):
            items = [dict(scalar_fields(row[3])) for row in rows(entry, 10408)]
            assert {item[1]: item[4] for item in items} == discard.QUANTITIES
            assert {item[1] for item in items if not item[3]} == {discard.CHEST}


def test_prepare_integration_session(tmp_path, monkeypatch):
    """Prepare a fresh role selection for one uninterrupted operator session.

    Args:
        tmp_path: Isolated directory for the profile and disposable accounts.
        monkeypatch: Test-local selection of the extended acceptance files.
    """
    database = tmp_path / "session.sqlite3"
    profile, layers = session_profile(tmp_path, monkeypatch)
    roster.prepare_roster(profile, database)
    accounts = {name: secrets.token_urlsafe(32) for name in roster.ACCOUNTS}
    formation.prepare_pneuma_account(profile, database, accounts, "third")
    with serve_profile(profile, database, accounts) as (_, game):
        shop.prepare_limit_account(game, "fourth", accounts["fourth"])
        (role,) = [row["id"] for row in game.roles("sixth") if row["name"] == "DiscardReady"]
        assert game.grant_item("sixth", role, discard.CHEST, discard.QUANTITIES[discard.CHEST])
        deadline = game.scenes[phoenix.DESTINATION].copy_deadline
    verify_controls(profile, database)
    launch = dict(world=layers[0], combat=layers[1], support=layers[2:], deadline=deadline)
    manifest = tmp_path / "profile.json"
    manifest.write_text(json.dumps(launch, default=str, indent=2) + "\n", encoding="utf-8")
    print(f"Session ready: roles=17 accounts=6 database={database} profile={manifest}")

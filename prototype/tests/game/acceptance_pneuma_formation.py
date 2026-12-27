"""Prepare unassigned Pneuma cards on a disposable copy of the active world."""

import json
from functools import partial

import test_global_game as fixture
from acceptance_profile import load_profile, serve_profile
from acceptance_trade import exchange, rows
from protocol.fixture_fields import integer
from test_pneuma_formation import attributes, change, packets

from pwm.config.world import load_object
from pwm.db import missions, pneuma, roles
from pwm.game.global_inventory import USE_ITEM, load_bag
from pwm.game.global_item_data import read_selected_rows

SCROLLS = {13000: 1, 13040: 3, 13340: 18}


def add_scrolls(bag, bag_data):
    """Check all three activation links before extending a private item selection.

    Args:
        bag: Editable lab inventory definition.
        bag_data: Mounted item tables containing the scroll scripts.
    """
    wanted = {str(item): str(card) for item, card in SCROLLS.items()}
    columns = ("ScriptId", "UseParamA", "UseParamC")
    originals = read_selected_rows(bag_data, "UsableItem", columns, wanted)
    assert originals == {
        item: {"ScriptId": "291", "UseParamA": card, "UseParamC": "0"} for item, card in wanted.items()
    }
    for item in wanted:
        bag["items"].setdefault(item, {"bound": True})


def prepare_profile(tmp_path):
    """Use CDN item definitions for the control scrolls in a disposable inventory profile.

    Args:
        tmp_path: Private directory for the derived inventory selection.

    Returns:
        Validated acceptance profile with the additional scrolls and the inventory file path.
    """
    files, args, _, _ = load_profile()
    assert files.model.game.pneuma_formation is not None, "Mount prototype/config/acceptance/pneuma-formation.toml"
    bag = load_object(args.game_bag, "--game-bag", encoding="utf-8")
    add_scrolls(bag, args.game_bag_data)
    bag_path = tmp_path / "pneuma-formation-bag.json"
    bag_path.write_text(json.dumps(bag, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return load_profile(argv=("--game-bag", str(bag_path))), bag_path


def test_prepare_pneuma_formation_role(tmp_path):
    """Check the mounted lesson and leave an empty lineup for the Global APK.

    Args:
        tmp_path: Private directory for the new role and its extended inventory profile.
    """
    profile, bag_path = prepare_profile(tmp_path)
    database = tmp_path / "pneuma-formation.sqlite3"
    prepare_pneuma_account(profile, database, {"local": fixture.TEST_KEY}, "local")
    print(f"bag={bag_path}")


def prepare_pneuma_account(profile, database, accounts, owner):
    """Leave three activated, unequipped cards for the specified diagnostic owner.

    Args:
        profile: Acceptance world with the scrolls and Pneuma formation enabled.
        database: New or shared disposable roster.
        accounts: Diagnostic credentials for this run.
        owner: Owner of the new character.
    """
    serve = partial(serve_profile, profile, database, accounts)
    case = fixture.GlobalGameTest()

    def enter(client):
        """Check the feature switch before acknowledging scene entry.

        Args:
            client: Authenticated owner of the prepared role.

        Returns:
            Initial updates from the acknowledged scene.
        """
        case.take(client, 10003)
        selected = exchange(client, 11271, integer(1, role))
        assert rows(selected, 12354) == [{1: 0, 2: role}]
        assert rows(selected, 12035)[0][1445] == 1
        return exchange(client, 10276, integer(1, 1))

    with serve() as (web, game):
        assert not game.recharge_catalog and game.test_recharges is None
        lesson = game.missions[1939]
        assert game.pneuma and (lesson.unlock_function, lesson.unlock_function_min_level) == (108, 40)
        assert lesson.pickup_prerequisite.pickup_mission_id == 1938
        role = game.create_role(owner, "PneumaReady", {2: 0, 3: 1}, [])["id"]
        with web.transaction(write=True) as db:
            roles.save_stats(db, role, level=55)
            intro = {1938} | {
                mission.mission_id for mission in game.mission_function_unlocks if mission.unlock_function == 108
            }
            for mission in sorted(intro):
                assert missions.accept(db, role, mission, missions.TURNED_IN, None)
        for item in SCROLLS:
            assert game.grant_item(owner, role, item, 1)
        with web.transaction() as db:
            guids = {stack.item_id: stack.guid for stack in load_bag(db, role).values() if stack.item_id in SCROLLS}
        _, ticket = case.ticket(web, accounts[owner])
        with case.connect(game, ticket) as client:
            entry = enter(client)
            assert 108 in packets(entry, 10433)[0].f1
            (initial,) = packets(entry, 11109)
            assert initial.f3 == 0 and not initial.f1 and list(initial.f2) == [2, 3, 102]
            for item, card in SCROLLS.items():
                used = exchange(client, USE_ITEM, integer(1, 0) + integer(2, guids[item]) + integer(3, 1))
                (update,) = packets(used, 11109)
                assert update.f3 == 3 and [(c.f1, c.f2, c.f6, c.f9) for c in update.f1] == [(card, 1, -1, -1)]
            base = attributes(client)
            assert packets(change(client, 1), 11109)[0].f1[0].f6 == 2
            paired = change(client, 18, slot=3)
            assert list(packets(paired, 10769)[0].f1) == [34]
            full = (base[0] + 109, base[1] + 19, base[2] + 216)
            assert attributes(client) == full

    with serve() as (web, game):
        _, ticket = case.ticket(web, accounts[owner])
        with case.connect(game, ticket) as client:
            restored = enter(client)
            (snapshot,) = packets(restored, 11109)
            assert {c.f1: (c.f9, c.f6) for c in snapshot.f1} == {1: (0, 2), 3: (-1, -1), 18: (0, 3)}
            assert [list(message.f1) for message in packets(restored, 10769)] == [[34], []]
            assert attributes(client) == full
            for slot in (2, 3):
                removed = change(client, 0, slot=slot, operation=1)
                assert packets(removed, 11109)[0].f3 == 7
                assert not packets(removed, 10769)[0].f1
            assert attributes(client) == base
            assert rows(exchange(client, 10792), 10289) == [{1: 0}]
        with web.transaction() as db:
            assert {card: (shards, rank) for card, shards, rank in pneuma.cards(db, role)} == dict.fromkeys(
                SCROLLS.values(), (0, 1)
            )
            assert not list(pneuma.deployments(db, role))
            assert not {stack.item_id for stack in load_bag(db, role).values()} & SCROLLS.keys()
    print(
        f"PneumaReady account={owner} role={role} level=55 base={base} "
        f"lesson=1939 prerequisite=1938 function=108 option=12035[1445] database={database}"
    )

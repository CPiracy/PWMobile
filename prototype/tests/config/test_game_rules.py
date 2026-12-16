"""Verify game settings against actual world state and Global messages."""

import sqlite3
from contextlib import closing
from functools import partial

import pytest
import test_global_game as fixture
import test_global_practice as practice
from pydantic import ValidationError

from pwm.config.models import Game
from pwm.game import global_ground_items, local_party
from pwm.game.global_game import DELETE_OBJECT, GlobalGameServer
from pwm.game.global_inventory import load_bag
from pwm.protocol.global_wire import integer, scalar_fields


@pytest.fixture
def harness(tmp_path):
    """Create a Global game test harness with independent persistent storage.

    Args:
        tmp_path: Temporary database directory.

    Returns:
        A fresh TCP harness.
    """
    game = fixture.GlobalGameTest()
    game.directory = tmp_path
    game.database = tmp_path / "game.sqlite3"
    return game


@pytest.mark.parametrize("policy", ["deny", "destroy"])
def test_discard_policy(harness, policy):
    """Honor the explicit discard policy on removable bag stacks.

    Args:
        harness: Temporary world.
        policy: Rule under test.
    """
    bag = {"slots": 1, "items": {"71001": {"max_stack": 10, "bound": False, "discardable": True}}}
    with (
        harness.serve(bag=bag) as (web, game),
        harness.connect(game, harness.ticket(web, fixture.TEST_KEY)[1]) as client,
        closing(web.connect()) as database,
    ):
        web.settings.game.discard = policy
        harness.take(client, 10003)
        role = harness.create(client, "DiscardOwner")
        harness.read_scene(client, role)
        assert game.grant_item("local", role, 71001, 3)
        client.send(10276, integer(1, 1))
        harness.take(client, 11606)
        guid = dict(scalar_fields(harness.take(client, 10408)[3]))[2]
        client.send(10310, integer(1, guid))
        if policy == "destroy":
            harness.take(client, 10408)
        harness.flush_commands(client)
        assert bool(load_bag(database, role)) == (policy == "deny")
        assert not database.execute("SELECT 1 FROM global_ground_drops").fetchall()


def test_practice_bonus(harness):
    """Convert the configured chance to whole percentage points per pill.

    Args:
        harness: Temporary world.
    """
    profile = practice.PROFILE | {"breakthrough": {"stage": 2, "pill_id": 2075, "chance_per_pill": 60}}
    bag = {"slots": 2, "items": {"2075": {"max_stack": 10, "bound": True}}}

    def configured(world, *args, **kwargs):
        """Configure the world before validating Practice rules.

        Args:
            world: Local API listener.
            *args: Game listener arguments.
            **kwargs: Game profile.

        Returns:
            Configured listener.
        """
        world.settings.game.breakthrough_bonus = 0.29
        return GlobalGameServer(world, *args, practice=profile, **kwargs)

    with harness.serve(game_factory=configured, bag=bag, starting_stats=practice.STATS) as (_, game):
        assert game.practice[practice.NODE].breakthroughs[0].chance_per_pill == 29


@pytest.mark.parametrize("invalid", [{"discard": "delete"}, {"breakthrough_bonus": 0.001}, {"breakthrough_bonus": 0}])
def test_unrepresentable_game_rules(invalid):
    """Reject policies that cannot be represented in game operations.

    Args:
        invalid: Unsupported rule.
    """
    with pytest.raises(ValidationError):
        Game(**invalid)


def test_party_invitation(harness):
    """Persist the configured invitation deadline.

    Args:
        harness: Temporary world.
    """
    with harness.serve() as (web, game), closing(web.connect()) as db, db:
        leader, target = (
            game.create_role(account, name, {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            for account, name in (("local", "First"), ("second", "Second"))
        )
        local_party.apply(db, leader, {"action": "invite", "target": target}, 1000, invite_seconds=45)
        assert db.execute("SELECT expires_at FROM party_invites").fetchone()[0] == 1045


def test_ground_lifetime(harness):
    """Expire a visible personal object and reject collection after its deadline.

    Args:
        harness: Temporary world.
    """
    bag = harness.pickup_bag_from_tables()
    now = 1000

    def timed_world(world, *args, **kwargs):
        """Start the test listener with a three-second lifetime.

        Args:
            world: API listener.
            *args: TCP listener arguments.
            **kwargs: Game profile.

        Returns:
            Configured listener.
        """
        world.settings.game.ground_seconds = 3
        world.clock = lambda: now
        return GlobalGameServer(world, *args, **kwargs)

    with harness.serve(game_factory=timed_world, bag=bag) as (web, game), closing(web.connect()) as db:
        with harness.connect(game, harness.ticket(web, fixture.TEST_KEY)[1]) as client:
            harness.take(client, 10003)
            role = harness.create(client, "TimedDrop")
            harness.read_scene(client, role)
            client.send(10276, integer(1, 1))
            harness.take(client, 11606)
            obj = game.spawn_bag_drop("local", role, 6000, 3)
            assert harness.take(client, 11292)[1] == obj
            now += 3
            assert harness.take(client, DELETE_OBJECT)[1] == obj
            client.send(10483, integer(1, obj))
            assert harness.take(client, 12749) == {1: obj, 2: 1}
            assert not load_bag(db, role)
            assert not db.execute("SELECT 1 FROM global_ground_drops").fetchall()


def test_legacy_drop_migration():
    """Keep the original owner and unlimited lifetime during migration."""
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE global_ground_drops (obj_id INTEGER PRIMARY KEY, character_id INTEGER)")
        db.execute("INSERT INTO global_ground_drops VALUES (23, 1)")
        global_ground_items.initialize_ground_drops(db)
        global_ground_items.initialize_ground_drops(db)
        assert not global_ground_items.expire_ground_drops(db, 1000000)
        assert db.execute("SELECT character_id, party_id, expires_at FROM global_ground_drops").fetchall() == [
            (1, None, None)
        ]


def test_native_invitation_expiry(harness):
    """Stop showing an expired invitation and permit a fresh one.

    Args:
        harness: Temporary world.
    """
    now = 1000
    with harness.serve(game_factory=partial(GlobalGameServer, scene_players=True)) as (web, game):
        web.clock = lambda: now
        web.settings.game.invite_seconds = 5
        with (
            harness.connect(game, harness.ticket(web, fixture.TEST_KEY)[1]) as target,
            harness.connect(game, harness.ticket(web, fixture.OTHER_KEY)[1]) as leader,
        ):
            for client, name in ((target, "Target"), (leader, "Leader")):
                harness.take(client, 10003)
                role = harness.create(client, name)
                harness.read_scene(client, role)
                client.send(10276, integer(1, 1))
            invitee = harness.take(leader, 12507)[4]
            harness.take(target, 12507)
            leader.send(11649, integer(1, invitee))
            first = harness.take(target, 11422)
            now += 4
            leader.send(11649, integer(1, invitee))
            harness.flush_commands(leader)
            harness.flush_commands(target)
            now += 1
            leader.send(11649, integer(1, invitee))
            assert harness.take(target, 11422)[3] != first[3]

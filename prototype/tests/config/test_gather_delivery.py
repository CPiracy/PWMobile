"""Check the material, energy, depletion and mail writes of gathering."""

import sqlite3
from contextlib import closing

import pytest
import test_global_game as fixture
from skills_examples import SKILLS

from pwm.config.documents import ConfigFiles
from pwm.game.global_craft import gather_once
from pwm.game.global_delivery import ItemDelivery
from pwm.game.global_game import GlobalGameServer, Scene
from pwm.game.global_mail import MAIL_UPDATE
from pwm.protocol.global_wire import integer


@pytest.mark.parametrize("policy", ["mail", "bag_or_mail"])
def test_gather_delivery(tmp_path, policy):
    """Charge one gather and send one attachment for two requests at a depleted point."""
    config = tmp_path / "policy.toml"
    config.write_text(f'economy.delivery.craft = "{policy}"')
    settings = ConfigFiles.load([config]).model

    def configured(world, *args, **kwargs):
        """Start the game with the configured crafting policy."""
        world.settings = settings
        return GlobalGameServer(world, *args, **kwargs)

    harness = fixture.GlobalGameTest()
    harness.database = tmp_path / "game.sqlite3"
    craft = SKILLS["craft"] | {"min_role_level": 1}
    bag = {"slots": 1, "items": {"9": {"max_stack": 10, "bound": False}, "10": {"max_stack": 1, "bound": True}}}
    with (
        harness.serve(
            Scene(11, (1, 2, 3)),
            game_factory=configured,
            craft=craft,
            bag=bag,
            starting_stats=fixture.LAB_STARTING_STATS,
        ) as (web, game),
        harness.connect(game, harness.ticket(web, fixture.TEST_KEY)[1]) as client,
        closing(web.connect()) as db,
    ):
        harness.take(client, 10003)
        role = harness.create(client, "Gatherer")
        harness.read_scene(client, role, config={587: 0, 2147: 1})
        client.send(10276, integer(1, 1))
        if policy == "bag_or_mail":
            assert game.grant_item("local", role, 10, 1)
        db.execute("""CREATE TRIGGER reject_source BEFORE INSERT ON global_gather_depleted
                    BEGIN SELECT RAISE(FAIL,'refuse gathering'); END""")
        grant = ItemDelivery.for_world(web, "craft", "Gathering")
        with pytest.raises(sqlite3.IntegrityError), web.transaction(write=True) as conn:
            gather_once(conn, role, game.bag, game.craft.source, 1, web.clock(), grant=grant)
        assert not db.execute("SELECT item_id FROM global_mail").fetchall()
        db.execute("DROP TRIGGER reject_source")
        for _ in range(2):
            client.send(12377, integer(1, 8) + integer(2, 0))
        client.send(1)
        events = []
        while (packet := client.receive()) != (2, b""):
            assert packet is not None
            if packet[0] == 1:
                client.send(2)
            events.append(packet[0])
        assert events.count(MAIL_UPDATE) == events.count(10161) == events.count(12062) == 1
        rows = db.execute("SELECT item_id,quantity,bound FROM global_mail")
        assert list(map(tuple, rows)) == [(9, 3, 0)]
        assert db.execute("SELECT COUNT(*) FROM global_bag").fetchone()[0] == (policy == "bag_or_mail")
        assert tuple(db.execute("SELECT vigor,gathered,made FROM global_craft_roles").fetchone()) == (79, 1, 0)

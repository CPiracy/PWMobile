"""Exercise regular and overflow mail delivery for combined and crafted items."""

import sqlite3
from contextlib import closing

import pytest
import test_global_game as fixture

from pwm.config.models import Settings
from pwm.game import global_craft as craft
from pwm.game.global_delivery import ItemDelivery
from pwm.game.global_inventory import BAG_SCHEMA, add_items, load_bag, parse_bag
from pwm.game.global_mail import MAIL_UPDATE, inbox, initialize_mail

BAG = {"slots": 2, "items": {str(i): {"max_stack": 10, "bound": i == 2} for i in (1, 2, 3)}}


def test_combine_inherits_binding_by_mail():
    """A bound ingredient makes the mailed product bound even if its catalog entry is unbound."""
    case = fixture.GlobalGameTest()
    case.setUp()

    def factory(world, *args, **kwargs):
        """Configure Combine before the world initializes the mailbox."""
        world.settings = Settings.model_validate({"economy": {"delivery": {"craft": "mail"}}})
        recipes = {"12": {"material": 2, "quantity": 3, "product": 3}}
        return fixture.GlobalGameServer(world, *args, item_combine=recipes, **kwargs)

    try:
        with case.serve(bag=BAG, game_factory=factory) as (web, game):
            _, ticket = case.ticket(web, fixture.TEST_KEY)
            with case.connect(game, ticket) as client:
                case.take(client, 10003)
                role = case.create(client, "Builder")
                case.read_scene(client, role, config={587: 0, 2147: 1})
                assert game.grant_item("local", role, 2, 6)
                client.send(10276, fixture.integer(1, 1))
                case.take(client, 11606)
                case.take(client, 10408)
                case.take(client, 12432)
                client.send(12104, bytes.fromhex("08 0c 10 01 18 00"))
                case.take(client, 10408)
                packet = case.take(client, MAIL_UPDATE)
                item = dict(fixture.scalar_fields(packet[16]))
                assert (item[1], item[3], item[4]) == (3, 1, 1)
                case.flush_commands(client)
                with web.transaction() as db:
                    assert [(s.item_id, s.quantity) for s in load_bag(db, role).values()] == [(2, 3)]
                    assert len(inbox(db, role, int(web.clock()))) == 1
    finally:
        case.doCleanups()


@pytest.mark.parametrize("policy, mailed", [("mail", [2, 3]), ("bag_or_mail", [3])])
def test_recipe_and_bonus_delivered_together(policy, mailed):
    """Abort both grants and the material cost if the byproduct cannot be mailed."""
    bag = parse_bag(BAG)
    recipe = craft.Recipe(
        item_id=2,
        quantity=2,
        material_id=1,
        material_quantity=3,
        vigor=5,
        skill_level=1,
        byproduct=craft.Byproduct(3, 1, 1.0),
    )
    with closing(sqlite3.connect(":memory:")) as db:
        with db:
            db.execute(BAG_SCHEMA)
            initialize_mail(db)
            assert add_items(db, 1, bag, 1, 5)
            db.execute(
                "CREATE TRIGGER skip_bonus BEFORE INSERT ON global_mail WHEN NEW.item_id=3 BEGIN SELECT RAISE(IGNORE); END"
            )
        with pytest.raises(sqlite3.IntegrityError), db:
            craft.make_recipe(db, 1, bag, recipe, grant=ItemDelivery(policy, "Craft", 10))
        assert not inbox(db, 1, 10)
        assert [s.quantity for s in load_bag(db, 1).values()] == [5]
        with db:
            db.execute("DROP TRIGGER skip_bonus")
            grant = ItemDelivery(policy, "Craft", 10)
            assert craft.make_recipe(db, 1, bag, recipe, grant=grant)
        assert sorted(letter.item_id for letter in inbox(db, 1, 10)) == mailed
        assert [letter.item_id for letter in grant.letters] == mailed
        assert [(s.item_id, s.quantity) for s in load_bag(db, 1).values()] == (
            [(1, 2)] if policy == "mail" else [(1, 2), (2, 2)]
        )

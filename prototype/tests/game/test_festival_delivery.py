"""Check festival delivery across the inventory, quota and mail transaction."""

import sqlite3

import pytest
import test_global_game as fixture
from test_toml_festival import BAG, RUN

from pwm.config.documents import ConfigFiles
from pwm.db.query import run_ddl
from pwm.game.global_game import GlobalGameServer
from pwm.game.global_mail import claim, inbox


@pytest.mark.parametrize(
    ("delivery", "slots", "mailed"),
    [("mail", 2, True), ("bag", 2, False), ("bag_or_mail", 2, False), ("bag_or_mail", 1, True)],
)
def test_exchange_delivery(tmp_path, delivery, slots, mailed):
    """Retry a committed exchange after a rule change without granting a second item."""
    path = tmp_path / "exchange.toml"
    path.write_text(RUN + f'[economy.delivery]\nevent="{delivery}"\n')
    settings = ConfigFiles.load([path]).model
    case = fixture.GlobalGameTest()
    case.setUp()

    def factory(world, *args, **kwargs):
        """Use the selected rules before initializing storage."""
        world.settings = settings
        return GlobalGameServer(world, *args, **kwargs)

    try:
        with case.serve(bag=BAG | {"slots": slots}, game_factory=factory) as (web, game):
            case.ticket(web, fixture.TEST_KEY)
            web.clock = lambda: 100
            role = game.create_role("local", "Trader", {2: 0, 3: 1}, [])["id"]
            assert game.grant_item("local", role, 1, 5)
            args = (web.account_for_session("local"), role, "first", "exchange", 41, 3)
            if mailed:
                with web.transaction(write=True) as db:
                    run_ddl(db, "CREATE TRIGGER skip_mail BEFORE INSERT ON global_mail BEGIN SELECT RAISE(IGNORE); END")
                with pytest.raises(sqlite3.IntegrityError):
                    game.change_inventory_stack(*args)
                with web.transaction(write=True) as db:
                    run_ddl(db, "DROP TRIGGER skip_mail")
            result = game.change_inventory_stack(*args)
            settings.economy.delivery["event"] = "bag" if mailed else "mail"
            assert game.change_inventory_stack(*args) == result
            items = [(i["item_id"], i["quantity"]) for i in result["items"]]
            assert items == ([(1, 3)] if mailed else [(1, 3), (3, 1)])
            if mailed:
                with web.transaction(write=True) as db:
                    (letter,) = inbox(db, role, 100)
                    assert (letter.item_id, letter.quantity, letter.bound) == (3, 1, True)
                    claimed = claim(db, role, letter.guid, 100, game.bag, {})
                    assert (claimed is not None) == (slots == 2)
                    assert claim(db, role, letter.guid, 100, game.bag, {}) is None
            elif game.mail is not None:
                with web.transaction(write=False) as db:
                    assert not list(inbox(db, role, 100))
    finally:
        case.doCleanups()

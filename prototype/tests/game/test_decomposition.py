"""Exercise manual decomposition using synthetic CommonItem rows and explicit server rules."""

import sqlite3
from contextlib import closing

import pytest
import test_global_game as fixture

from pwm.config.documents import ConfigFiles
from pwm.game.global_decompose import decompose, resolve_decomposition
from pwm.game.global_delivery import ItemDelivery
from pwm.game.global_inventory import BAG_SCHEMA, add_items, load_bag
from pwm.game.global_item_data import backpack_from_tables
from pwm.game.global_mail import inbox, initialize_mail
from pwm.protocol.catalog import command_type


@pytest.fixture
def bag(tmp_path):
    """Use a shared rule for two inputs and an unrelated output item."""
    common = (
        "Id\tMaxStackSize\tBindType\tCanUse\tMinLevelRequire\tMaxLevelRequire\t"
        "NeedXiuZhenLv\tIsSeasonLimit\tProfessionRequire\tSexReq\tDecomposeId\n"
        "5000\t10\t1\t0\t1\t999\t-1\t0\t-1\t-1\t100\n"
        "5001\t10\t0\t0\t1\t999\t-1\t0\t-1\t-1\t100\n"
        "6000\t10\t0\t0\t1\t999\t-1\t0\t-1\t-1\t-1\n"
    )
    uses = "Id\tScriptId\tIsSkillUse\tConsumeFlag\tUseParamA\tUseParamB\tCoolDownId\n"
    (tmp_path / "CommonItem_JD.txt").write_text(common)
    (tmp_path / "UsableItem_JD.txt").write_text(uses)
    items = {str(i): {"bound": i == 5000} for i in (5000, 5001, 6000)}
    return backpack_from_tables(tmp_path, {"slots": 2, "items": items})


RULE = """[craft.decompose.100]
items = [{id=6000, quantity=2}]
"""


@pytest.mark.parametrize("item", [5000, 5001])
def test_shared_decomposition_rule_over_tcp(tmp_path, bag, item):
    """Check quantity, binding, refusal of automatic decomposition and sequence replay."""
    path = tmp_path / "recipes.toml"
    path.write_text(RULE)
    case = fixture.GlobalGameTest()
    case.setUp()

    def factory(world, *args, **kwargs):
        """Configure the output by table rule ID without supplying item IDs as inputs."""
        world.settings = ConfigFiles.load([path]).model
        return fixture.GlobalGameServer(world, *args, **kwargs)

    try:
        with case.serve(bag=bag, game_factory=factory) as (web, game):
            _, ticket = case.ticket(web, fixture.TEST_KEY)
            with case.connect(game, ticket) as client:
                case.take(client, 10003)
                role = case.create(client, "Recycler")
                case.read_scene(client, role)
                assert game.grant_item("local", role, item, 7)
                client.send(10276, fixture.integer(1, 1))
                case.take(client, 11606)
                guid = dict(fixture.scalar_fields(case.take(client, 10408)[3]))[2]
                request = command_type(11256)
                valid = request(f1=guid, f2=2, f3=False).SerializeToString()
                for refused in (
                    request(f1=guid, f2=2, f3=True).SerializeToString(),
                    request(f1=guid, f2=8).SerializeToString(),
                    request(f1=guid, f2=0).SerializeToString(),
                    request(f1=guid + 10, f2=1).SerializeToString(),
                    valid + fixture.integer(2, 1),
                    valid + fixture.integer(4, 1),
                ):
                    client.send(11256, refused)
                    case.flush_commands(client)
                seq = client.sequence
                client.send(11256, valid)
                source = dict(fixture.scalar_fields(case.take(client, 10408)[3]))
                result = dict(fixture.scalar_fields(case.take(client, 10408)[3]))
                assert (source[1], source[2], source[4]) == (item, guid, 5)
                assert (result[1], result[3], result[4]) == (6000, int(item == 5000), 4)
                client.sequence = seq
                client.send(11256, valid)
                case.flush_commands(client)
                client.send(11256, request(f1=guid, f2=4).SerializeToString())
                case.flush_commands(client)
                with web.transaction() as db:
                    assert [(s.item_id, s.quantity) for s in load_bag(db, role).values()] == [(item, 5), (6000, 4)]
    finally:
        case.doCleanups()


@pytest.mark.parametrize(
    "before,after", [("100", "6000"), ("6000", "8000"), ("6000", "5000"), ("2}", "2, chance=0.1}")]
)
def test_invalid_decomposition_rule(tmp_path, bag, before, after):
    """Fail startup on unlinked rules, unknown products, direct loops and unsupported chances."""
    path = tmp_path / "bad.toml"
    path.write_text(RULE.replace(before, after))
    with pytest.raises(ValueError, match=r"craft.decompose"):
        resolve_decomposition(bag, ConfigFiles.load([path]).model.craft.decompose)


def test_foreign_stack_and_mail_rollback(tmp_path, bag):
    """Leave materials intact until the owner's mailbox accepts the attachment."""
    path = tmp_path / "craft.toml"
    path.write_text(RULE)
    recipes = resolve_decomposition(bag, ConfigFiles.load([path]).model.craft.decompose)
    with closing(sqlite3.connect(":memory:")) as db:
        with db:
            db.execute(BAG_SCHEMA)
            initialize_mail(db)
            assert add_items(db, 1, bag, 5000, 7)
            guid = load_bag(db, 1)[0].guid
            db.execute("CREATE TRIGGER stop BEFORE INSERT ON global_mail BEGIN SELECT RAISE(IGNORE); END")
        assert decompose(db, 2, bag, recipes, guid, 4, ItemDelivery("mail", "Decomposition", 1)) is None
        with pytest.raises(sqlite3.IntegrityError), db:
            decompose(db, 1, bag, recipes, guid, 4, ItemDelivery("mail", "Decomposition", 1))
        assert not inbox(db, 1, 1)
        assert load_bag(db, 1)[0].quantity == 7
        with db:
            db.execute("DROP TRIGGER stop")
            assert decompose(db, 1, bag, recipes, guid, 4, ItemDelivery("mail", "Decomposition", 1))
        (letter,) = inbox(db, 1, 1)
        assert (letter.item_id, letter.quantity, letter.bound) == (6000, 8, True)
        assert load_bag(db, 1)[0].quantity == 3

"""Check Pneuma maximum health in the live world and during ordinary recovery."""

from contextlib import closing
from functools import partial

import test_global_pneuma as fixture
import test_pneuma_formation as formation
from acceptance_trade import exchange
from loopback_client import position
from protocol.fixture_fields import integer
from test_global_game import LAB_STARTING_STATS, TEST_KEY

from pwm.config.models import Settings
from pwm.db import pneuma, roles
from pwm.game.global_game import Scene, SceneNpc


def test_pneuma_health_uses_the_same_cap_for_stats_treatment_and_profile_restart(tmp_path):
    """Apply or remove only the Pneuma portion of the saved role's maximum health."""
    case = formation.PneumaFormationTest()
    case.database = tmp_path / "pneuma-health.sqlite3"
    vendor = SceneNpc(600, 612, (0, 0, 0), 1, 0, recovery_silver=7)
    shop = {
        "shop_id": 91,
        "scene_class": 41,
        "npc_data_id": 612,
        "radius": 2,
        "starting_balances": {"0": 20},
        "offers": {"62": {"item_id": 13000, "buy_currency": 0, "buy_price": 7, "sell_currency": 0, "sell_price": 1}},
    }
    serve = partial(
        case.serve,
        Scene(41, (0, 0, 0), npcs=(vendor,)),
        bag=fixture.BAG,
        quest=fixture.QUEST,
        starting_stats=LAB_STARTING_STATS,
        shop=shop,
    )
    configured = Settings.model_validate({"game": {"pneuma_formation": formation.FORMATION}})
    base = LAB_STARTING_STATS["1:0"]["max_hp"]

    def connect(web, game):
        """Use a fresh session so a restart never reuses client frame numbers."""
        return case.connect(game, case.ticket(web, TEST_KEY)[1])

    def select(client):
        """Restore the selected role and obtain its live health packet."""
        case.take(client, 10003)
        exchange(client, 11271, integer(1, role))
        return exchange(client, 10276, integer(1, 1))

    def live_health(replies):
        """Return the health pair from the native live attribute packet."""
        return [(m.f2, m.f5) for m in formation.packets(replies, 12432) if m.HasField("f5")]

    def health(client):
        """Read the same health pair from the private Stats view."""
        (stats,) = formation.packets(exchange(client, 12356), 10333)
        return stats.f1.f6, stats.f1.f7

    with serve(settings=configured) as (web, game), connect(web, game) as client:
        role = case.create_with_cards(web, game, client, "PneumaHealth")
        exchange(client, 13032, position((1, 0, 0)))
        assert health(client) == (base, base)
        with closing(web.connect()) as db, db:
            db.execute("""
                CREATE TRIGGER reject_pneuma_health BEFORE UPDATE OF max_hp ON global_role_stats
                BEGIN SELECT RAISE(IGNORE); END
                """)
        blocked = formation.change(client, 1)
        assert not formation.packets(blocked, 11109) and not live_health(blocked)
        with web.transaction() as db:
            assert not list(pneuma.deployments(db, role))
        with closing(web.connect()) as db, db:
            db.execute("DROP TRIGGER reject_pneuma_health")
        equipped = formation.change(client, 1)
        assert live_health(equipped) == [(base, base + 36)]
        assert health(client) == (base, base + 36)
        assert live_health(exchange(client, 10531, integer(1, vendor.server_id))) == [(base + 36, base + 36)]
        assert health(client) == (base + 36, base + 36)

        with web.transaction(write=True) as db:
            roles.adjust_max_hp(db, role, 7, "Could not save independent test growth")
            pneuma.save_shards(db, role, 1, 5)
        grown = formation.change(client, 1, slot=0, formation=-1, operation=3)
        assert live_health(grown) == [(base + 36, base + 50)]
        assert health(client) == (base + 36, base + 50)

    with serve() as (web, game), connect(web, game) as client:
        assert live_health(select(client)) == [(base + 7, base + 7)]
        assert health(client) == (base + 7, base + 7)
        assert not formation.packets(formation.change(client, 1, operation=1), 11109)

    with serve(settings=configured) as (web, game), connect(web, game) as client:
        assert live_health(select(client)) == [(base + 7, base + 50)]
        treated = exchange(client, 10531, integer(1, vendor.server_id))
        assert live_health(treated) == [(base + 50, base + 50)]
        removed = formation.change(client, 1, operation=1)
        assert live_health(removed) == [(base + 7, base + 7)]
        assert health(client) == (base + 7, base + 7)
        with web.transaction() as db:
            assert tuple(pneuma.card(db, role, 1)) == (0, 2)
            assert not list(pneuma.deployments(db, role))

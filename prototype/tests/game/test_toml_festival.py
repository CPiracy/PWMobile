"""Exercise run-scoped festival exchanges through the local inventory API."""

import pytest
import test_global_game as fixture

from pwm.config.documents import ConfigFiles
from pwm.game.global_game import GlobalGameServer
from pwm.game.global_inventory import parse_bag, resolve_festivals

BAG = {"slots": 4, "items": {str(i): {"max_stack": 10, "bound": True} for i in (1, 2, 3)}}
RUN = """
[events.41]
start = "1970-01-01T00:01:40Z"
end = "1970-01-01T00:03:20Z"
limit = 1
materials = [{id = 1, quantity = 2}]
[[events.41.rewards]]
items = [{id = 3, quantity = 1}]
"""


def test_run_boundaries_and_limits(tmp_path):
    """Treat a new run as a separate limit and keep spending atomic."""
    path = tmp_path / "runs.toml"
    path.write_text(RUN + RUN.replace("41", "42"))
    settings = ConfigFiles.load([path]).model
    case = fixture.GlobalGameTest()
    case.setUp()

    def factory(world, *args, **kwargs):
        world.settings = settings
        return GlobalGameServer(world, *args, **kwargs)

    try:
        with case.serve(bag=BAG, game_factory=factory) as (web, game):
            owner, _ = case.ticket(web, fixture.TEST_KEY)
            role = game.create_role("local", "Trader", {2: 0, 3: 1}, [])["id"]
            assert game.grant_item("local", role, 1, 5)

            def exchange(run, token):
                data = {"action": "exchange", "request_id": token, "run_id": run, "item_id": 3}
                return fixture.request(web.server_port, "POST", f"/characters/{role}/inventory", owner, data)

            web.clock = lambda: 99
            assert exchange(41, "early")[0] == 409
            web.clock = lambda: 100
            first = exchange(41, "first")
            assert first[0] == 200 and exchange(41, "first") == first
            assert exchange(41, "again")[0] == 409
            web.clock = lambda: 200
            assert exchange(42, "late")[0] == 409
            web.clock = lambda: 199
            status, receipt = exchange(42, "second")
            assert status == 200
            assert [(item["item_id"], item["quantity"]) for item in receipt["items"]] == [(1, 1), (3, 2)]
    finally:
        case.doCleanups()


@pytest.mark.parametrize("old,new", [("40Z", "40"), ("id = 3", "id = 4"), ("id = 3", "id = 3, chance = 0.3")])
def test_bad_event(tmp_path, old, new):
    """Reject ambiguous times, unknown items and random exchanges before play."""
    path = tmp_path / "bad.toml"
    path.write_text(RUN.replace(old, new))
    with pytest.raises(ValueError):
        resolve_festivals(parse_bag(BAG), ConfigFiles.load([path]).model.events)

"""Read the authored system market through the local JSON API."""

from contextlib import contextmanager

import pytest
from listeners import running_listeners
from test_local_world import request
from test_scenario_launch import configured_options
from test_system_market import PROFILE

from pwm.api.local_world import LocalWorldServer
from pwm.config.documents import ConfigFiles
from pwm.config.world import game_options
from pwm.game.global_game import GlobalGameServer

ROUTE = "/world/system-market"
ACCOUNTS = {"first": "system-market-first-synthetic-login", "second": "system-market-second-synthetic-login"}


@pytest.fixture
def market_world(tmp_path):
    """Reopen one disposable world with an operator-authored catalogue.

    Args:
        tmp_path: Isolated directory for the profile and SQLite file.

    Returns:
        Context manager factory for the local JSON listener.
    """
    (tmp_path / "mask.bin").write_bytes(b"synthetic")
    path = tmp_path / "market.toml"

    @contextmanager
    def serve(profile=PROFILE):
        """Load profile text and serve the loopback HTTP listener.

        Args:
            profile: Authored TOML text for this launch.

        Yields:
            Port of the local HTTP listener.
        """
        path.write_text(profile)
        scene, options = game_options(configured_options(ConfigFiles.load([path])))
        with (
            LocalWorldServer(tmp_path / "world.sqlite3", port=0, accounts=ACCOUNTS) as world,
            GlobalGameServer(world, 0, scene, **options) as game,
        ):
            world.game = game
            with running_listeners(world):
                yield world.server_port

    return serve


def login(port, account):
    """Authenticate one disposable account and return its session token.

    Args:
        port: Local HTTP listener port.
        account: Identifier of a configured test account.

    Returns:
        The account's bearer token.
    """
    status, response = request(port, "POST", "/session", ACCOUNTS[account])
    assert status == 201
    return response["token"]


def test_system_market_api_order_and_independent_clients(market_world):
    """Interleave pages and reload the operator's settings between launches.

    Args:
        market_world: Factory for servers using successive catalogue profiles.
    """
    with market_world() as port:
        first, second = login(port, "first"), login(port, "second")
        summary = {
            "page_size": 2,
            "categories": [
                {"name": "empty", "page_count": 0},
                {"name": "single", "page_count": 1},
                {"name": "several", "page_count": 2},
            ],
        }
        assert request(port, "GET", ROUTE, first) == (200, summary)
        assert request(port, "GET", ROUTE, second) == (200, summary)
        second_page = {"category": "several", "page": 2, "page_count": 2, "items": [7]}
        empty_page = {"category": "empty", "page": 1, "page_count": 0, "items": []}
        assert request(port, "GET", ROUTE + "?category=several&page=2", first) == (200, second_page)
        assert request(port, "GET", ROUTE + "?category=empty&page=1", first) == (200, empty_page)
        assert request(port, "GET", ROUTE + "?page=1&category=several", second) == (
            200,
            {"category": "several", "page": 1, "page_count": 2, "items": [12, 9]},
        )
        assert request(port, "GET", ROUTE + "?category=several&page=2", first) == (200, second_page)
        assert request(port, "GET", ROUTE, first) == (200, summary)
        assert request(port, "POST", ROUTE, first, {}) == (404, {"error": "unknown_route"})

    changed = PROFILE.replace("page_size = 2", "page_size = 1").replace("[12, 9, 7]", "[7, 12]")
    changed = changed.replace("categories.single", 'categories."space café"')
    with market_world(changed) as port:
        first = login(port, "first")
        assert request(port, "GET", ROUTE, first) == (
            200,
            {
                "page_size": 1,
                "categories": [
                    {"name": "empty", "page_count": 0},
                    {"name": "space café", "page_count": 1},
                    {"name": "several", "page_count": 2},
                ],
            },
        )
        assert request(port, "GET", ROUTE + "?category=several&page=1", first) == (
            200,
            {"category": "several", "page": 1, "page_count": 2, "items": [7]},
        )
        assert request(port, "GET", ROUTE + "?category=space%20caf%C3%A9&page=1", first) == (
            200,
            {"category": "space café", "page": 1, "page_count": 1, "items": [9]},
        )


@pytest.mark.parametrize(
    "query",
    (
        "?",
        "?category=several",
        "?page=1",
        "?category=several&page=1&extra=1",
        "?category=several&category=empty&page=1",
        "?category=several&page=1&page=2",
        "?category=&page=1",
        "?category=several&page=",
        "?category=missing&page=1",
        "?category=empty&page=2",
        "?category=several&page=3",
        "?category=several&page=0",
        "?category=several&page=-1",
        "?category=several&page=01",
        "?category=several&page=1.0",
        "?category=several&page=99999999999",
        "?category=%ZZ&page=1",
        "?category=%FF&page=1",
        "?category=several&page=1&",
        pytest.param("?category=" + "x" * 4096 + "&page=1", id="oversize"),
    ),
)
def test_system_market_api_invalid_queries(market_world, query):
    """Reject malformed and out-of-range explicit page requests.

    Args:
        market_world: Factory for the configured local server.
        query: Invalid query suffix to send verbatim.
    """
    with market_world() as port:
        token = login(port, "first")
        assert request(port, "GET", ROUTE + query, token) == (400, {"error": "invalid_system_market_page"})


def test_system_market_api_requires_session_and_catalogue(market_world):
    """Use ordinary local authentication and the disabled-route response.

    Args:
        market_world: Factory for servers with and without a catalogue.
    """
    with market_world() as port:
        assert request(port, "GET", ROUTE) == (401, {"error": "session_required"})
        assert request(port, "GET", ROUTE + "?category=empty&page=1", "first.invalid") == (
            401,
            {"error": "session_required"},
        )
    disabled = PROFILE.split("[scenario.profiles.system_market]")[0]
    with market_world(disabled) as port:
        token = login(port, "first")
        assert request(port, "GET", ROUTE, token) == (404, {"error": "unknown_route"})
        assert request(port, "GET", ROUTE + "?category=empty&page=1", token) == (404, {"error": "unknown_route"})

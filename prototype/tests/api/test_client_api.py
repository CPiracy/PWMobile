"""Use the client HTTPS routes with a throwaway local account and test certificate."""

import base64
import json
import shutil
import sqlite3
import ssl
import subprocess
import time
from contextlib import ExitStack, closing, contextmanager
from http.client import HTTPSConnection
from threading import Thread

import pytest

from pwm.api.client import ClientWorldServer
from pwm.api.local_world import LocalWorldServer
from pwm.config.models import Settings

HTTPS_TIMEOUT = 5
LOGIN = {"account_id": "lesson", "password": "only-a-lab-example", "remember": True}


@pytest.fixture(scope="module")
def tls(tmp_path_factory):
    """Create a short-lived root for loopback HTTPS without changing system trust.

    Args:
        tmp_path_factory: Pytest's temporary directory provider.

    Returns:
        Server and client contexts, the public certificate and ephemeral file paths.
    """
    if not shutil.which("openssl"):
        pytest.skip("OpenSSL is needed for the loopback TLS fixture")
    folder = tmp_path_factory.mktemp("client-api")
    cert = folder / "test.pem"
    key = folder / "test.key"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            "/CN=localhost",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
            "-addext",
            "basicConstraints=critical,CA:TRUE",
            "-keyout",
            str(key),
            "-out",
            str(cert),
        ],
        check=True,
        capture_output=True,
    )
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(cert, key)
    return server, ssl.create_default_context(cafile=str(cert)), cert.read_bytes(), cert, key


@pytest.fixture
def database(tmp_path):
    """Register a disposable lesson account before enabling the restricted API.

    Args:
        tmp_path: Isolated directory for a fresh world.

    Returns:
        Path of the seeded SQLite file.
    """
    path = tmp_path / "lesson.db"
    with LocalWorldServer(path, port=0, allow_registration=True) as server:
        assert server.create_account(LOGIN["account_id"], LOGIN["password"])
    return path


def client_requests(port, context):
    """Bind the HTTPS checks to a local listener in this or another process.

    Args:
        port: Local server port.
        context: TLS context trusting the test certificate.

    Returns:
        Request function for this listener.
    """

    def call(method, route, status, data=None, token=None):
        """Send one test request and check status and cache policy.

        Args:
            method: HTTP method.
            route: Absolute path on the test server.
            status: Expected status code.
            data: Optional JSON request object.
            token: Optional disposable authorization value.

        Returns:
            Parsed JSON, the public certificate, or None for an empty response.
        """
        headers = {}
        if token is not None:
            headers["Authorization"] = "Bearer " + token
        if data is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(data)
        conn = HTTPSConnection("127.0.0.1", port, context=context, timeout=HTTPS_TIMEOUT)
        try:
            conn.request(method, route, body=data, headers=headers)
            reply = conn.getresponse()
            assert reply.status == status
            assert reply.getheader("Cache-Control") == "no-store"
            content = reply.read()
            if status == 204:
                assert not content
                return None
            if route == "/server/ca" and status == 200:
                assert reply.getheader("Content-Type") == "application/x-pem-file"
                return content
            return json.loads(content)
        finally:
            conn.close()

    return call


@contextmanager
def serve(path, tls, *, now=None, factors=None, ca=None, **options):
    """Serve the isolated mobile API, closing all its workers before returning.

    Args:
        path: Test world's database.
        tls: Pair of TLS contexts and certificate.
        now: Controlled Unix clock for the client API.
        factors: Test-only second factors by local account.
        ca: Public CA text to offer, if any.
        **options: Overrides for client settings.

    Yields:
        The running world and an HTTPS request helper.
    """
    settings = Settings(server={"client": {"name": "Лунная гавань", **options}})
    with ClientWorldServer(path, port=0, tls=tls[0], settings=settings, factors=factors, public_ca=ca) as server:
        if now is not None:
            server.clock = now
        listener = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
        listener.start()

        try:
            yield server, client_requests(server.server_port, tls[1])
        finally:
            server.shutdown()
            listener.join(5)
            assert not listener.is_alive()


def test_client_public_routes(tls, database):
    """Expose just a name and a separately verified public certificate.

    Args:
        tls: Disposable HTTPS fixture.
        database: File with a registered account.
    """
    with serve(database, tls, ca=tls[2]) as (_, call):
        assert call("GET", "/server", 200) == {"server_name": "Лунная гавань"}
        assert call("GET", "/server/ca", 200).replace(b"\r\n", b"\n") == tls[2].replace(b"\r\n", b"\n")
        for method, path in (
            ("GET", "/bootstrap"),
            ("GET", "/world/catalog"),
            ("GET", "/world/system-market"),
            ("GET", "/world/system-market?category=sample&page=1"),
            ("POST", "/accounts"),
            ("POST", "/game/tickets"),
        ):
            assert call(method, path, 404) == {"error": "unknown_route"}
    with serve(database, tls) as (_, call):
        assert call("GET", "/server/ca", 404) == {"error": "unknown_route"}


def test_client_requires_tls_and_treats_the_ca_as_public_only(tls, database):
    """Reject cleartext service or a public file containing extra records.

    Args:
        tls: Disposable HTTPS fixture.
        database: File with a registered account.
    """
    settings = Settings(server={"client": {"name": "Test"}})
    with pytest.raises(ValueError, match="TLS"):
        ClientWorldServer(database, port=0, settings=settings)
    for ca in (b"not a certificate", tls[2] + b"other record", tls[2] * 2):
        with pytest.raises(ValueError, match="certificate"):
            ClientWorldServer(database, port=0, tls=tls[0], settings=settings, public_ca=ca)


FACTOR = {"lesson": base64.b32encode(b"12345678901234567890").decode("ascii")}


def test_remember_across_restart_and_refuse_reuse(tls, database):
    """Continue after two days offline and contain a lost renewal to one device.

    Args:
        tls: Disposable HTTPS fixture.
        database: SQLite file shared across restarts.
    """
    when = [1000]

    def clock():
        """Return the test time in Unix seconds."""
        return when[0]

    with serve(database, tls, now=clock, access_seconds=20, refresh_seconds=259200) as (_, call):
        a, b = [call("POST", "/session", 201, LOGIN) for _ in range(2)]
        assert set(a) == set(b) == {"access_token", "refresh_token", "expires_in"}
        assert a["expires_in"] == 20
        assert (
            len({a[k] for k in ("access_token", "refresh_token")} | {b[k] for k in ("access_token", "refresh_token")})
            == 4
        )
        transient = call("POST", "/session", 201, {**LOGIN, "remember": False})
        assert set(transient) == {"access_token", "expires_in"}
        assert transient["access_token"].encode() not in database.read_bytes()
        for value in a["access_token"], a["refresh_token"], LOGIN["password"]:
            assert value.encode() not in database.read_bytes()
        call("DELETE", "/session", 204, token=transient["access_token"])
        call("DELETE", "/session", 401, token=transient["access_token"])
    when[0] += 2 * 86400
    with serve(database, tls, now=clock, access_seconds=55, refresh_seconds=259200) as (_, call):
        call("DELETE", "/session", 401, token=a["access_token"])

        def refresh(issued, status):
            """Submit the continuation associated with one test device.

            Args:
                issued: Session response returned by the lesson server.
                status: Expected status code.

            Returns:
                Reply to the renewal request.
            """
            return call("POST", "/session/refresh", status, {"refresh_token": issued["refresh_token"]})

        a2 = refresh(a, 200)
        assert a2["refresh_token"] != a["refresh_token"] and a2["access_token"] != a["access_token"]
        assert a2["expires_in"] == 55
        assert refresh(a, 401) == {"error": "invalid_refresh"}
        assert refresh(a2, 401) == {"error": "invalid_refresh"}
        call("DELETE", "/session", 401, token=a2["access_token"])
        b2 = refresh(b, 200)
        call("DELETE", "/session", 204, token=b2["access_token"])
        refresh(b2, 401)


def test_wrong_login_and_throttle(tls, database):
    """Share one retry policy across password attempts until cooldown elapses.

    Args:
        tls: Disposable HTTPS fixture.
        database: Test account database.
    """
    with serve(database, tls, now=lambda: 59, attempt_limit=2, cooldown_seconds=25) as (server, call):
        for _ in range(2):
            assert call("POST", "/session", 401, {**LOGIN, "password": "wrong-input-for-test"}) == {
                "error": "invalid_credentials"
            }
        assert call("POST", "/session", 429, LOGIN)["error"] == "too_many_attempts"
        server.clock = lambda: 84
        call("POST", "/session", 201, LOGIN)
        call("POST", "/session", 400, {**LOGIN, "remember": 1})
        call("POST", "/session", 400, LOGIN, token="lab")
        call("POST", "/session/refresh", 400, {"refresh_token": False})


def test_totp_verifies_once_and_preserves_choice(tls, database):
    """Use RFC 6238's public example at 59 seconds, truncated to six digits.

    Args:
        tls: Disposable HTTPS fixture.
        database: Test account database.
    """
    with serve(database, tls, now=lambda: 59, factors=FACTOR, challenge_seconds=12) as (_, call):
        challenge = call("POST", "/session", 202, LOGIN)
        assert set(challenge) == {"challenge_id", "expires_in"}
        assert challenge["expires_in"] == 12
        body = {"challenge_id": challenge["challenge_id"], "code": "287082"}
        assert call("POST", "/session/totp", 401, {**body, "code": "987654"}) == {"error": "invalid_code"}
        first = call("POST", "/session/totp", 201, body)
        assert "refresh_token" in first
        call("POST", "/session/totp", 401, body)
    with serve(database, tls, now=lambda: 59, factors=FACTOR, challenge_seconds=12) as (server, call):
        call("POST", "/session/totp", 401, body)
        challenge = call("POST", "/session", 202, {**LOGIN, "remember": False})
        body["challenge_id"] = challenge["challenge_id"]
        call("POST", "/session/totp", 401, body)
        server.clock = lambda: 60
        grant = call("POST", "/session/totp", 201, {**body, "code": "359152"})
        assert set(grant) == {"access_token", "expires_in"}
        call("POST", "/session/refresh", 200, {"refresh_token": first["refresh_token"]})
        challenge = call("POST", "/session", 202, LOGIN)
        server.clock = lambda: 72
        assert call("POST", "/session/totp", 401, {"challenge_id": challenge["challenge_id"], "code": "359152"}) == {
            "error": "invalid_challenge"
        }
        call("POST", "/session", 400, LOGIN, token="test")
        call("POST", "/game/tickets", 404, token=grant["access_token"])
    with pytest.raises(ValueError, match="factor"), serve(database, tls):
        pytest.fail("A previously enrolled account must keep its second factor")


def test_challenge_limit_survives_new_password_checks(tls, database):
    """Bound retries even when another device asks for a fresh challenge.

    Args:
        tls: Disposable HTTPS fixture.
        database: Test account database.
    """
    with serve(database, tls, now=lambda: 59, factors=FACTOR, attempt_limit=2) as (_, call):
        for _ in range(2):
            challenge = call("POST", "/session", 202, LOGIN)
            body = {"challenge_id": challenge["challenge_id"], "code": "987654"}
            call("POST", "/session/totp", 401, body)
        call("POST", "/session/totp", 429, {**body, "code": "287082"})
        call("POST", "/session", 429, LOGIN)


def test_enrollment_invalidates_old_remembered_device(tls, database):
    """Stop saved password-only continuations when an operator adds a factor.

    Args:
        tls: Disposable HTTPS fixture.
        database: Test account database.
    """
    with serve(database, tls) as (_, call):
        earlier = call("POST", "/session", 201, LOGIN)
    with serve(database, tls, factors=FACTOR) as (_, call):
        call("POST", "/session/refresh", 401, {"refresh_token": earlier["refresh_token"]})
        call("POST", "/session", 202, LOGIN)
    with pytest.raises(ValueError, match="factor"), LocalWorldServer(database, port=0):
        pytest.fail("The diagnostic API must not serve an enrolled world")


def test_locked_out_challenges_do_not_reopen_on_another_password(tls, database):
    """Prevent parallel challenges from multiplying the account's retry budget.

    Args:
        tls: Disposable HTTPS fixture.
        database: Test account database.
    """
    with serve(database, tls, now=lambda: 59, factors=FACTOR, attempt_limit=2) as (_, call):
        first, second = [call("POST", "/session", 202, LOGIN)["challenge_id"] for _ in range(2)]
        for challenge in first, second:
            call("POST", "/session/totp", 401, {"challenge_id": challenge, "code": "987654"})
        call("POST", "/session/totp", 429, {"challenge_id": first, "code": "287082"})


@pytest.mark.parametrize("factor", ["invalid input", "123", True, "", "MZXW6==="])
def test_bad_factor_never_silently_disables_totp(tls, database, factor):
    """Reject unreadable enrollment before listening to the first client.

    Args:
        tls: Disposable HTTPS fixture.
        database: Test account database.
        factor: Value incompatible with the external TOTP profile.
    """
    with pytest.raises(ValueError, match="factor"), serve(database, tls, factors={"lesson": factor}):
        pytest.fail("Missing or unusable second factor")


@contextmanager
def game_world(path, tls, **options):
    """Attach the loopback gameplay listener to the client HTTPS server.

    Args:
        path: Test world's database.
        tls: Test certificate and contexts.
        **options: World time and session policy.

    Yields:
        Running web and game servers, HTTPS helper and TCP fixture.
    """
    import loopback_client as fixture

    from pwm.game.global_game import GlobalGameServer, Scene

    with (
        serve(path, tls, **options) as (world, call),
        GlobalGameServer(world, 0, Scene(11, fixture.SPAWN), send_mask=fixture.SERVER_MASK) as game,
    ):
        world.game = game
        worker = Thread(target=game.serve_forever, kwargs={"poll_interval": 0.02})
        worker.start()
        try:
            yield world, game, call, fixture.LoopbackCase()
        finally:
            game.shutdown()
            worker.join(5)
            assert not worker.is_alive()


def ticket(call, session):
    """Request a ticket on this device without transferring the active socket.

    Args:
        call: Test HTTPS client.
        session: Device grant returned by the lesson.

    Returns:
        One opaque local game ticket.
    """
    grant = call("POST", "/session/ticket", 201, token=session["access_token"])
    assert set(grant) == {"ticket", "expires_in"} and 0 < grant["expires_in"] <= 120
    return grant["ticket"]


def test_two_devices_switch_only_on_accepted_tcp_login(tls, database):
    """Hand the world from A to B and back without another sign-in.

    Args:
        tls: Disposable HTTPS fixture.
        database: Test account database.
    """
    from pwm.protocol.global_wire import LOGIN_RESULT

    with game_world(database, tls) as (world, game, call, case):
        a = call("POST", "/session", 201, LOGIN)
        call("POST", "/session/ticket", 401)
        call("POST", "/session/ticket", 400, {}, token=a["access_token"])
        call("POST", "/session/ticket", 401, token=a["refresh_token"])
        first = ticket(call, a)
        with case.connect(game, first) as left:
            assert case.take(left, LOGIN_RESULT).get(1, 0) == 0
            owner = world.account_for_session("lesson")
            connection = owner.game_socket
            b = call("POST", "/session", 201, LOGIN)
            b2 = call("POST", "/session/refresh", 200, {"refresh_token": b["refresh_token"]})
            second = ticket(call, b2)
            waiting = ticket(call, a)
            assert connection is not None and owner.game_socket is connection
            with case.connect(game, first) as repeated:
                assert case.take(repeated, LOGIN_RESULT)[1] == 1
            assert owner.game_socket is connection
            with case.connect(game, second) as right:
                assert case.take(right, LOGIN_RESULT).get(1, 0) == 0
                assert left.receive_before_disconnect() is None
                second_socket = owner.game_socket
                b3 = call("POST", "/session/refresh", 200, {"refresh_token": b2["refresh_token"]})
                assert second_socket is not connection and owner.game_socket is second_socket
                with case.connect(game, waiting) as back:
                    assert case.take(back, LOGIN_RESULT).get(1, 0) == 0
                    assert right.receive_before_disconnect() is None
                    connection = owner.game_socket
                    call("DELETE", "/session", 204, token=b3["access_token"])
                    assert owner.game_socket is connection
                    call("DELETE", "/session", 204, token=a["access_token"])
                    assert back.receive_before_disconnect() is None
                    assert owner.game_socket is None


def test_revoked_ticket_and_expired_ticket_cannot_replace_the_player(tls, database):
    """Check device attribution at TCP acceptance as well as HTTPS issuance.

    Args:
        tls: Disposable HTTPS fixture.
        database: Test account database.
    """
    from pwm.protocol.global_wire import LOGIN_RESULT

    with game_world(database, tls, now=lambda: 100, access_seconds=20) as (world, game, call, case):
        a, b = [call("POST", "/session", 201, LOGIN) for _ in range(2)]
        invalid = ticket(call, a)
        call("DELETE", "/session", 204, token=a["access_token"])
        expired = ticket(call, b)
        world.clock = lambda: 115
        c = call("POST", "/session", 201, LOGIN)
        with case.connect(game, ticket(call, c)) as playing:
            assert case.take(playing, LOGIN_RESULT).get(1, 0) == 0
            account = world.account_for_session("lesson")
            active = account.game_socket
            world.clock = lambda: 120
            for value in (invalid, expired, "f" * 32):
                with case.connect(game, value) as rejected:
                    assert case.take(rejected, LOGIN_RESULT)[1] == 1
                assert account.game_socket is active
            call("POST", "/session/ticket", 401, token=b["access_token"])


def test_tcp_login_from_saved_device_after_restart(tls, database):
    """Recreate the active account from a continuation after a clean restart.

    Args:
        tls: Disposable HTTPS fixture.
        database: Test account database.
    """
    from pwm.protocol.global_wire import LOGIN_RESULT

    with serve(database, tls, now=lambda: 59, factors=FACTOR) as (_, call):
        login = call("POST", "/session", 202, LOGIN)
        signed = call("POST", "/session/totp", 201, {"challenge_id": login["challenge_id"], "code": "287082"})
    with game_world(database, tls, now=lambda: 59 + 2 * 86400, factors=FACTOR) as (_, game, call, case):
        renewal = {"refresh_token": signed["refresh_token"]}
        saved = call("POST", "/session/refresh", 200, renewal)
        with case.connect(game, ticket(call, saved)) as player:
            assert case.take(player, LOGIN_RESULT).get(1, 0) == 0
            call("POST", "/session/refresh", 401, renewal)
            assert player.receive_before_disconnect() is None


def test_concurrent_device_admissions_leave_one_socket(tls, database):
    """Race two legitimate local players and inspect the resulting live endpoint.

    Args:
        tls: Disposable HTTPS fixture.
        database: Test account database.
    """
    import socket
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    with game_world(database, tls) as (world, game, call, _), ExitStack() as stack:
        sessions = [call("POST", "/session", 201, LOGIN) for _ in range(2)]
        previous = ticket(call, sessions[0])
        tickets = [ticket(call, entry) for entry in sessions]
        pairs = [tuple(stack.enter_context(sock) for sock in socket.socketpair()) for _ in sessions]
        assert game.redeem_ticket(previous.encode(), pairs[0][0]) is None
        barrier = Barrier(2, timeout=5)

        def enter(index):
            """Redeem one independently issued ticket while the other request is ready.

            Args:
                index: Device position in the fixture.

            Returns:
                The accepted account and grant ID.
            """
            barrier.wait()
            return game.redeem_ticket(tickets[index].encode(), pairs[index][0])

        with ThreadPoolExecutor(2) as workers:
            outcomes = list(workers.map(enter, range(2)))
        assert all(outcomes)
        owner = world.account_for_session("lesson")
        assert all(result[0] is owner for result in outcomes)
        winner = next(i for i, connection in enumerate(pairs) if connection[0] is owner.game_socket)
        loser = 1 - winner
        assert owner.token == outcomes[winner][1] and owner.token != outcomes[loser][1]
        for _, peer in pairs:
            peer.settimeout(3)
        assert pairs[loser][1].recv(1) == b""
        call("DELETE", "/session", 204, token=sessions[loser]["access_token"])
        owner.game_socket.sendall(b"x")
        assert pairs[winner][1].recv(1) == b"x"
        call("DELETE", "/session", 204, token=sessions[winner]["access_token"])
        assert pairs[winner][1].recv(1) == b""


def test_unavailable_game_does_not_clear_saved_login(tls, database):
    """Allow a device to continue signing in if no game port was selected.

    Args:
        tls: Disposable HTTPS fixture.
        database: Test account database.
    """
    with serve(database, tls) as (_, call):
        saved = call("POST", "/session", 201, LOGIN)
        reply = call("POST", "/session/ticket", 503, token=saved["access_token"])
        assert reply == {"error": "game_unavailable"}
        call("POST", "/session/refresh", 200, {"refresh_token": saved["refresh_token"]})


@pytest.mark.parametrize("problem", ("no_tls", "registration", "diagnostic", "public_factors", "bad_factors", "valid"))
def test_client_cli_selects_only_the_authenticated_listener(database, tls, monkeypatch, problem):
    """Select the restricted listener and require valid external inputs.

    Args:
        database: Existing lesson database.
        tls: Disposable HTTPS fixture and paths.
        monkeypatch: Private environment and serve hook.
        problem: Optional configuration fault to exercise before serving.
    """
    from typer.testing import CliRunner

    from pwm.cli import app

    folder = database.parent
    cdn = folder / "public"
    cdn.mkdir()
    config = folder / "mobile.toml"
    content = '[server]\napi_port=0\ndatabase="lesson.db"\n[server.client]\nname="Lesson"\naccess_seconds=21\n'
    if problem != "no_tls":
        content += f"[scenario.inputs]\ntls_cert='{tls[3].as_posix()}'\ntls_key='{tls[4].as_posix()}'\n"
    config.write_text(content)
    monkeypatch.delenv("PWM_LAB_ACCESS_KEY", raising=False)
    monkeypatch.setenv("PWM_CLIENT_CA_FILE", str(tls[3]))
    grants = (cdn if problem == "public_factors" else folder) / "authenticators.toml"
    grants.write_text(
        '[totp]\nlesson="' + (FACTOR["lesson"] if problem != "bad_factors" else "invalid-factor-value") + '"\n'
    )
    monkeypatch.setenv("PWM_CLIENT_FACTORS_FILE", str(grants))
    if problem == "diagnostic":
        monkeypatch.setenv("PWM_LAB_ACCESS_KEY", "x" * 32)
    started = []

    def probe(server, *args, **kwargs):
        """Inspect the listener selected by the real CLI before returning.

        Args:
            server: Bound server.
            *args: Optional positional serving options.
            **kwargs: Optional named serving options.
        """
        started.append(type(server))
        if isinstance(server, ClientWorldServer):
            assert server.sign_ins.policy.access_seconds == 21
            assert server.public_ca.strip() == tls[2].replace(b"\r\n", b"\n").strip()
            assert set(server.sign_ins.factors) == {"lesson"}

    monkeypatch.setattr(LocalWorldServer, "serve_forever", probe)
    args = ["--config", str(config)]
    if problem == "public_factors":
        args.extend(["--cdn-root", str(cdn), "--cdn-port", "0"])
    if problem == "registration":
        args.append("--allow-registration")
    result = CliRunner().invoke(app, args)
    if problem == "valid":
        assert result.exit_code == 0, result.output
        assert started == [ClientWorldServer]
        assert "https://localhost:" in result.output
    else:
        assert result.exit_code == 2, result.output
        assert not started
        assert "invalid-factor-value" not in result.output
        assert "https://localhost:" not in result.output


@pytest.mark.parametrize("existing", [False, True])
def test_client_requires_an_existing_registered_account(tmp_path, tls, existing):
    """Report the client account requirement without suggesting diagnostic flags.

    Args:
        tmp_path: Isolated location for an empty or absent world.
        tls: Disposable local TLS contexts.
        existing: Start with a valid world containing no registered accounts.
    """
    path = tmp_path / "empty.db"
    if existing:
        with LocalWorldServer(path, port=0, allow_registration=True):
            pass
    with pytest.raises(ValueError) as failure, serve(path, tls):
        pytest.fail("A listener opened without a registered account")
    assert path.is_file() is existing
    assert "pre-registered" in str(failure.value)
    assert "--allow-registration" not in str(failure.value)


def test_installed_client_resumes_into_game(database, tls, installed_world):
    """Use split TOML, HTTPS and the same SQLite account after a process restart.

    Args:
        database: Registered local account.
        tls: Ephemeral loopback test certificate and contexts.
        installed_world: Launch the installed command outside its source directory.
    """
    from types import SimpleNamespace
    from urllib.parse import urlsplit

    import loopback_client as fixture
    import pyotp

    from pwm.protocol.global_wire import LOGIN_RESULT

    directory = database.parent / "operator"
    directory.mkdir()
    host = directory / "ports.toml"
    rules = directory / "world.toml"
    host.write_bytes(
        b'[server]\ndatabase="../lesson.db"\napi_port=0\ngame_port=0\n'
        b'[server.client]\nname="Lesson"\naccess_seconds=21\n'
    )
    rules.write_text(
        f"[scenario.inputs]\ntls_cert='{tls[3].as_posix()}'\ntls_key='{tls[4].as_posix()}'\n"
        "send_mask_file='test.bin'\n[scenario.profiles.scene]\nclass_id=11\nspawn=[1,2,3]\n",
        encoding="utf-8",
    )
    (directory / "test.bin").write_bytes(fixture.SERVER_MASK)
    factors = directory / "factors.toml"
    factors.write_text(f'[totp]\nlesson="{FACTOR["lesson"]}"\n', encoding="utf-8")
    inputs = {"PWM_CLIENT_CA_FILE": str(tls[3]), "PWM_CLIENT_FACTORS_FILE": str(factors)}
    with installed_world([host, rules], **inputs) as (api, game):
        assert api.startswith("https://") and game.startswith("tcp://")
        call = client_requests(urlsplit(api).port, tls[1])
        assert call("GET", "/server", 200) == {"server_name": "Lesson"}
        call("GET", "/bootstrap", 404)
        challenge = call("POST", "/session", 202, LOGIN)
        verifier = pyotp.TOTP(FACTOR["lesson"])
        remaining = verifier.interval - time.time() % verifier.interval
        if remaining <= HTTPS_TIMEOUT:
            time.sleep(remaining + 0.05)
        body = {"challenge_id": challenge["challenge_id"], "code": verifier.now()}
        first = call("POST", "/session/totp", 201, body)
        assert first["expires_in"] == 21
    with installed_world([rules, host], **inputs) as (api, game):
        call = client_requests(urlsplit(api).port, tls[1])
        saved = call("POST", "/session/refresh", 200, {"refresh_token": first["refresh_token"]})
        assert first["refresh_token"] != saved["refresh_token"]
        listener = SimpleNamespace(server_address=("127.0.0.1", urlsplit(game).port))
        case = fixture.LoopbackCase()
        with case.connect(listener, ticket(call, saved)) as player:
            assert case.take(player, LOGIN_RESULT).get(1, 0) == 0
            call("DELETE", "/session", 204, token=saved["access_token"])
            assert player.receive_before_disconnect() is None
        call("POST", "/session/refresh", 401, {"refresh_token": saved["refresh_token"]})


@contextmanager
def skip_write(database, event):
    """Simulate a SQLite trigger skipping one kind of required write.

    Args:
        database: Disposable fixture database opened by the running service.
        event: Trigger event chosen by this test.

    Yields:
        The period in which matching rows are silently skipped.
    """
    with closing(sqlite3.connect(database)) as db:
        db.execute(f"CREATE TRIGGER skip_write BEFORE {event} BEGIN SELECT RAISE(IGNORE); END")
        try:
            yield
        finally:
            db.execute("DROP TRIGGER skip_write")


@pytest.mark.parametrize("event", ["INSERT ON client_factors", "DELETE ON client_devices"])
def test_enrollment_cannot_skip_a_required_write(tls, database, event):
    """Leave every prior sign-in intact if enabling the factor cannot complete.

    Args:
        tls: Local HTTPS fixture.
        database: Registered account with initially no second factor.
        event: Failed enrollment or revocation step.
    """
    with serve(database, tls) as (_, call):
        grants = [call("POST", "/session", 201, LOGIN) for _ in range(2)]
    with skip_write(database, event), pytest.raises(sqlite3.IntegrityError), serve(database, tls, factors=FACTOR):
        pytest.fail("Incomplete enrollment opened the server")
    with serve(database, tls) as (_, call):
        for grant in grants:
            call("POST", "/session/refresh", 200, {"refresh_token": grant["refresh_token"]})
    with serve(database, tls, factors=FACTOR) as (_, call):
        call("POST", "/session", 202, LOGIN)


@pytest.mark.parametrize("event", ["INSERT ON client_devices", "UPDATE ON client_factors"])
def test_skipped_sign_in_preserves_the_pending_code(tls, database, event):
    """Commit a sign-in and its one-time step together or report a storage error.

    Args:
        tls: Local HTTPS fixture.
        database: File with one registered account.
        event: Failed device or factor write.
    """
    with serve(database, tls, now=lambda: 59, factors=FACTOR) as (_, call):
        challenge = call("POST", "/session", 202, LOGIN)
        body = {"challenge_id": challenge["challenge_id"], "code": "287082"}
        with skip_write(database, event):
            assert call("POST", "/session/totp", 503, body) == {"error": "storage_unavailable"}
        call("POST", "/session/totp", 201, body)
        call("POST", "/session/totp", 401, body)


@pytest.mark.parametrize("event", ["INSERT ON client_spent_refresh", "UPDATE ON client_devices"])
def test_skipped_refresh_preserves_the_previous_grant(tls, database, event):
    """Never acknowledge renewal without recording both sides of the rotation.

    Args:
        tls: Local HTTPS fixture.
        database: File with one registered account.
        event: Failed rotation step.
    """
    with serve(database, tls) as (_, call):
        session = call("POST", "/session", 201, LOGIN)
        body = {"refresh_token": session["refresh_token"]}
        with skip_write(database, event):
            assert call("POST", "/session/refresh", 503, body) == {"error": "storage_unavailable"}
    with serve(database, tls) as (_, call):
        call("POST", "/session/refresh", 200, body)


def test_skipped_logout_keeps_a_retriable_sign_out(tls, database):
    """Only acknowledge a completed revocation.

    Args:
        tls: Local HTTPS fixture.
        database: File with one registered account.
    """
    with serve(database, tls) as (_, call):
        session = call("POST", "/session", 201, LOGIN)
        token = session["access_token"]
        with skip_write(database, "DELETE ON client_devices"):
            assert call("DELETE", "/session", 503, token=token) == {"error": "storage_unavailable"}
        call("DELETE", "/session", 204, token=token)
        call("DELETE", "/session", 401, token=token)


def test_revocation_must_complete_before_the_failure_is_reported(tls, database):
    """Treat a rejected renewal with an uncommitted revocation as a storage error.

    Args:
        tls: Local HTTPS fixture.
        database: File with one registered account.
    """
    with serve(database, tls) as (_, call):
        session = call("POST", "/session", 201, LOGIN)
        body = {"refresh_token": session["refresh_token"]}
        replacement = call("POST", "/session/refresh", 200, body)
        with skip_write(database, "DELETE ON client_devices"):
            assert call("POST", "/session/refresh", 503, body) == {"error": "storage_unavailable"}
        call("POST", "/session/refresh", 401, body)
        call("DELETE", "/session", 401, token=replacement["access_token"])

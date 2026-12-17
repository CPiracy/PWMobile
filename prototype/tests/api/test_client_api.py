"""Use the client HTTPS routes with a throwaway local account and test certificate."""

import base64
import json
import shutil
import ssl
import subprocess
from contextlib import contextmanager
from http.client import HTTPSConnection
from threading import Thread

import pytest

from pwm.api.client import ClientWorldServer
from pwm.api.local_world import LocalWorldServer
from pwm.config.models import Settings

LOGIN = {"account_id": "lesson", "password": "only-a-lab-example", "remember": True}


@pytest.fixture(scope="module")
def tls(tmp_path_factory):
    """Create a short-lived root for loopback HTTPS without changing system trust.

    Args:
        tmp_path_factory: Pytest's temporary directory provider.

    Returns:
        Server and client contexts and the public PEM certificate.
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
    return server, ssl.create_default_context(cafile=str(cert)), cert.read_bytes()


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
            conn = HTTPSConnection("127.0.0.1", server.server_port, context=tls[1], timeout=5)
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

        try:
            yield server, call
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
        assert transient["access_token"] not in database.read_bytes().decode("latin1")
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

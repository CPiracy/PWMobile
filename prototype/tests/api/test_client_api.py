"""Use the client HTTPS routes with a throwaway local account and test certificate."""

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

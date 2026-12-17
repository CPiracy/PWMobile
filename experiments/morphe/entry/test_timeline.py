"""Exercise the Android lesson's acceptance log without an emulator."""

import pytest
from timeline import verify

LOGIN = """REPLY 1 /server 200
REPLY 2 /session 401
REPLY 3 /session 202
REPLY 4 /session/totp 401
REPLY 5 /session/totp 201
REPLY 6 /session/ticket 201
{"event":"game_login_accepted","roles":2}
CDN 7 ResVersion.txt 200
REPLY 8 /server 200
REPLY 9 /session/refresh 200
REPLY 10 /session/ticket 201
{"event":"game_login_accepted","roles":2}
CDN 11 ResVersion.txt 200"""


def test_complete():
    """Require both explicit sign-in and saved sign-in."""
    verify(LOGIN.splitlines())


@pytest.mark.parametrize(
    "change",
    [
        ("REPLY 3", "CDN 2 Review.txt 404\nREPLY 3"),
        ("CDN 7", "CDN 4"),
        ("/session/totp 201", "/session/totp 401"),
        ("/session/refresh 200", "/session/refresh 401"),
        ("/session/ticket 201", "/session/ticket 401"),
        ('"roles":2', '"roles":0'),
        ('"game_login_accepted"', '"other"'),
        ("CDN 11 ResVersion.txt 200", ""),
    ],
)
def test_incomplete(change):
    """Reject early requests and failed or missing operations."""
    with pytest.raises(ValueError):
        verify(LOGIN.replace(*change).splitlines())

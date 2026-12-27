"""Prepare the v0.1 roles for password sign-in over the restricted client HTTPS API."""

import os
import shutil
from pathlib import Path

import acceptance_roster as roster
import test_global_game as fixture
from acceptance_profile import load_profile, serve_profile
from api.test_client_api import client_requests, ticket
from api.test_client_api import tls as tls

from pwm.api.local_world import account_profiles, read_account_file

EXPECTED = {
    "first": {"AscendReady", "PracticeReady", "Phoenix1", "FateReady"},
    "second": {"Seller", "ChargeReady", "Phoenix2"},
    "third": {"Member", "Phoenix3"},
    "fourth": {"Visitor", "Phoenix4"},
    "fifth": {"AscendStart", "Phoenix5"},
    "sixth": {"DiscardReady", "Phoenix6"},
    "newcomer": set(),
}


def test_prepare_client_roster(tmp_path, tls):
    """Verify every password, one-use game ticket and owner on a copy of the clean roster.

    Only the newly generated database receives passwords. A second database absorbs
    device grants and logins so the operator can start with an untouched session history.

    Args:
        tmp_path: Private directory for the two disposable databases.
        tls: Ephemeral loopback certificate and its dedicated client trust context.
    """
    passwords = read_account_file(Path(os.environ["PWM_ROSTER_PASSWORDS"]))
    account_profiles(None, passwords)
    if passwords.keys() != EXPECTED.keys():
        raise ValueError("Provide separate lab passwords for first through sixth and newcomer")
    profile = load_profile()
    database = tmp_path / "v01-client.sqlite3"
    roster.prepare_roster(profile, database, passwords=passwords)

    probe = tmp_path / "session-check.sqlite3"
    shutil.copyfile(database, probe)
    case = fixture.GlobalGameTest()
    with serve_profile(profile, probe, None, client_tls=tls[0]) as (web, game):
        call = client_requests(web.server_port, tls[1])
        call("GET", "/bootstrap", 404)
        for name, expected in EXPECTED.items():
            login = {"account_id": name, "password": passwords[name], "remember": False}
            session = call("POST", "/session", 201, login)
            permit = ticket(call, session)
            with case.connect(game, permit) as client:
                fields = case.take(client, 10003, repeated=True)
                assert dict(fields)[1] == 0
                assert sorted(value.decode() for field, value in fields if field == 7) == sorted(expected)
            with case.connect(game, permit) as again:
                assert case.take(again, 10003)[1] == 1
            call("DELETE", "/session", 204, token=session["access_token"])
    print(f"Verified six client accounts with 15 roles and an empty newcomer in {database}")

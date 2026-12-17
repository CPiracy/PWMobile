"""Exercise file-backed device grants through the same SQLAlchemy world as gameplay."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from threading import Barrier

import pytest

from pwm.db import devices
from pwm.db.accounts import Accounts
from pwm.db.transaction import transaction


@pytest.fixture
def saved(tmp_path):
    """Provide one local identity with two independently remembered sign-ins.

    Args:
        tmp_path: Private workspace of this test.

    Returns:
        The SQLite path after both sign-ins commit.
    """
    path = tmp_path / "session.db"
    users = Accounts(path)
    users.upgrade()
    assert users.register("alice", b"fixture", b"test")
    with transaction(users.engine, write=True) as db:
        devices.initialize(db)
        for label in ("a", "b"):
            devices.start(db, "alice", label, digest(label), 150, digest(label + "r"), 500)
    return path


def digest(label):
    """Derive a deterministic digest for one artificial test handle.

    Args:
        label: Non-secret fixture label.

    Returns:
        SHA-256 digest compatible with the storage contract.
    """
    return sha256(label.encode()).digest()


def test_device_lifetimes_and_restart(saved):
    """Keep A active while B refreshes, then revoke only B on reuse.

    Args:
        saved: File containing the two logins.
    """
    store = Accounts(saved)
    with transaction(store.engine, write=True) as db:
        devices.initialize(db)
        assert devices.renew(db, digest("br"), digest("b2"), 200, digest("b2r"), 600, 110) == ("b", "alice", True)
    with transaction(Accounts(saved).engine, write=True) as db:
        assert devices.identify(db, digest("b"), 111) is None
        assert devices.identify(db, digest("b2"), 111) == ("b", "alice", 200)
        assert devices.identify(db, digest("a"), 111) == ("a", "alice", 150)
        assert devices.renew(db, digest("br"), digest("bad"), 200, digest("badr"), 600, 111) == ("b", "alice", False)
    with transaction(store.engine, write=True) as db:
        assert devices.identify(db, digest("b2"), 112) is None
        assert devices.renew(db, digest("b2r"), digest("b3"), 201, digest("b3r"), 600, 112) is None
        assert devices.identify(db, digest("a"), 150) is None
        assert devices.renew(db, digest("ar"), digest("a2"), 201, digest("a2r"), 600, 150) == ("a", "alice", True)
        assert devices.revoke(db, digest("a2"), 151) == ("a", "alice")
        assert devices.revoke(db, digest("a2"), 151) is None
        assert devices.renew(db, digest("a2r"), digest("a3"), 250, digest("a3r"), 700, 151) is None


def test_expiry_and_no_remember(saved):
    """Reject expired refresh and access-only sessions even at the boundary.

    Args:
        saved: Path of the test world.
    """
    with transaction(Accounts(saved).engine, write=True) as db:
        devices.start(db, "alice", "ephemeral", digest("u"), 200, None, None)
        assert devices.identify(db, digest("u"), 199) == ("ephemeral", "alice", 200)
        assert devices.identify(db, digest("u"), 200) is None
        assert devices.renew(db, digest("ar"), digest("x"), 600, digest("xr"), 1000, 500) is None
        devices.prune(db, 500)
        assert db.get(devices.Device, "a") is None
        assert db.get(devices.Device, "ephemeral") is None


def test_failed_rotation_keeps_old_grant(saved):
    """Roll back all state if renewal cannot commit.

    Args:
        saved: Path of the test world.
    """
    store = Accounts(saved)
    with pytest.raises(RuntimeError, match="abort"), transaction(store.engine, write=True) as db:
        devices.renew(db, digest("ar"), digest("a2"), 200, digest("a2r"), 600, 120)
        raise RuntimeError("abort")
    with transaction(store.engine, write=True) as db:
        assert devices.identify(db, digest("a"), 120)
        assert devices.identify(db, digest("a2"), 120) is None
        assert devices.renew(db, digest("ar"), digest("next"), 200, digest("nr"), 600, 121) == ("a", "alice", True)


def test_one_rotation_before_replay_revocation(saved):
    """Commit a single renewal under contention and contain reuse to its device.

    Args:
        saved: Path of the test world.
    """
    engine = Accounts(saved).engine
    gate = Barrier(2, timeout=5)

    def update(label):
        """Start a simultaneous rotation on a separate SQLite connection.

        Args:
            label: Candidate for the next pair of grants.

        Returns:
            The rotation decision for this connection.
        """
        gate.wait()
        with transaction(engine, write=True) as db:
            return devices.renew(db, digest("ar"), digest(label), 200, digest(label + "r"), 600, 110)

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(update, ("p", "q")))
    assert sorted(results) == [("a", "alice", False), ("a", "alice", True)]
    with transaction(engine) as db:
        assert devices.identify(db, digest("p"), 111) is None
        assert devices.identify(db, digest("q"), 111) is None
        assert devices.identify(db, digest("b"), 111) == ("b", "alice", 150)

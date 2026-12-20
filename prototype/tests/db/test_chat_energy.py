"""Exercise character-scoped chat energy in existing SQLite game worlds."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import delete, insert

from pwm.db import chat_energy
from pwm.db.accounts import Accounts, Character
from pwm.db.errors import IntegrityError
from pwm.db.query import table_exists
from pwm.db.roles import Role
from pwm.db.schema import ensure_tables
from pwm.db.transaction import transaction


@pytest.fixture
def world(tmp_path):
    """Create a legacy role table and install its optional chat energy extension."""
    accounts = Accounts(tmp_path / "energy.db")
    accounts.upgrade()
    with transaction(accounts, write=True) as database:
        ensure_tables(database, Role)
        for role_id, name in ((1, "One"), (2, "Two")):
            database.execute(insert(Character).values(id=role_id, name=name, name_key=name.lower()))
            database.execute(
                insert(Role).values(character_id=role_id, sex=0, profession=1, hair=0, face=0, body=0, x=1, y=1, z=1)
            )
    with transaction(accounts, write=True) as database:
        chat_energy.ensure_schema(database)
    return accounts


def test_spend_and_credit_preserve_explicit_zero_and_isolate_roles(world):
    """Keep the initial grant lazy and cap only the current character's actual credit."""
    with transaction(world, write=True) as database:
        assert chat_energy.balance(database, 1, initial=12) == 12
        assert chat_energy.spend(database, 1, 0, initial=12)
        assert not chat_energy.spend(database, 1, 13, initial=12)
        assert database.get(chat_energy.ChatEnergy, 1) is None
        assert chat_energy.spend(database, 1, 12, initial=12)
        assert chat_energy.balance(database, 1, initial=99) == 0
        assert chat_energy.balance(database, 2, initial=12) == 12
        assert not chat_energy.spend(database, 1, 1, initial=99)
        assert chat_energy.credit(database, 1, 10, limit=7, initial=99) == 7
        assert chat_energy.credit(database, 1, 1, limit=5) == 0
        assert chat_energy.credit(database, 2, 0, limit=20, initial=12) == 0
        assert database.get(chat_energy.ChatEnergy, 2) is None
        assert chat_energy.balance(database, 1) == 7


def test_daily_credit_consumes_a_new_day_even_when_full(world):
    """Remember daily grants independently from spending and ordinary credits."""
    with transaction(world, write=True) as database:
        assert chat_energy.grant_daily(database, 1, 10, 8, limit=10, initial=4) == 6
        assert chat_energy.grant_daily(database, 1, 11, 8, limit=10) == 0
        assert chat_energy.spend(database, 1, 7)
        assert chat_energy.credit(database, 1, 1, limit=10) == 1
        assert chat_energy.grant_daily(database, 1, 11, 8, limit=10) == 0
        assert chat_energy.grant_daily(database, 1, 9, 8, limit=10) == 0
        assert chat_energy.grant_daily(database, 1, 12, 8, limit=10) == 6
        assert chat_energy.balance(database, 1) == 10
        assert database.get(chat_energy.ChatEnergy, 1).last_daily_day == 12
        assert chat_energy.grant_daily(database, 2, 12, 0, limit=10) == 0
        assert chat_energy.grant_daily(database, 2, 12, 8, limit=10) == 0
        assert chat_energy.balance(database, 2) == 0


@pytest.mark.parametrize(
    "operation,args,kwargs",
    (
        ("spend", (-1,), {}),
        ("spend", (True,), {}),
        ("spend", (0,), {"initial": -1}),
        ("balance", (), {"initial": -1}),
        ("credit", (-1,), {"limit": 10}),
        ("credit", (1,), {"limit": -1}),
        ("grant_daily", (1.5, 1), {"limit": 10}),
        ("grant_daily", (1, -1), {"limit": 10}),
    ),
)
def test_rejects_invalid_energy_without_creating_a_record(world, operation, args, kwargs):
    """Reject noninteger and negative energy inputs before touching persisted balances."""
    with transaction(world, write=True) as database:
        with pytest.raises(ValueError):
            getattr(chat_energy, operation)(database, 1, *args, **kwargs)
        assert database.get(chat_energy.ChatEnergy, 1) is None


def test_schema_upgrade_rollback_and_role_cascade(world):
    """Reinstall idempotently and leave transaction commit and role deletion to their owner."""
    with transaction(world, write=True) as database:
        assert chat_energy.grant_daily(database, 1, 7, 5, limit=10) == 5
        chat_energy.ensure_schema(database)
        assert chat_energy.balance(database, 1) == 5
    with pytest.raises(RuntimeError), transaction(world, write=True) as database:
        assert chat_energy.spend(database, 1, 3)
        assert chat_energy.grant_daily(database, 1, 8, 8, limit=10) == 8
        raise RuntimeError("rollback")
    with transaction(world, write=True) as database:
        assert chat_energy.balance(database, 1) == 5
        assert database.get(chat_energy.ChatEnergy, 1).last_daily_day == 7
        database.execute(delete(Role).where(Role.character_id == 1))
    with transaction(world) as database:
        assert database.get(chat_energy.ChatEnergy, 1) is None


def test_schema_constraints_and_missing_role(world):
    """Reject a negative balance or energy belonging to a nonexistent character."""
    with pytest.raises(IntegrityError), transaction(world, write=True) as database:
        database.execute(insert(chat_energy.ChatEnergy).values(character_id=1, balance=-1))
    with pytest.raises(IntegrityError), transaction(world, write=True) as database:
        chat_energy.credit(database, 3, 5, limit=10)
    with transaction(world) as database:
        assert database.get(chat_energy.ChatEnergy, 1) is None
        assert database.get(chat_energy.ChatEnergy, 3) is None


def test_game_energy_table_remains_optional_and_schema_rolls_back(tmp_path):
    """Install the optional table only in a successful game schema transaction."""
    accounts = Accounts(tmp_path / "http.db")
    accounts.upgrade()
    with transaction(accounts) as database:
        assert not table_exists(database, chat_energy.ChatEnergy)
    with transaction(accounts, write=True) as database:
        ensure_tables(database, Role)
    with pytest.raises(RuntimeError), transaction(accounts, write=True) as database:
        chat_energy.ensure_schema(database)
        assert table_exists(database, chat_energy.ChatEnergy)
        raise RuntimeError("abort game extension")
    with transaction(accounts) as database:
        assert not table_exists(database, chat_energy.ChatEnergy)


def test_concurrent_transactions_cannot_double_spend_or_repeat_a_daily_grant(world):
    """Serialize concurrent writes before evaluating the configured initial grant and day."""

    def spend(_):
        with transaction(world, write=True) as database:
            return chat_energy.spend(database, 1, 4, initial=5)

    def daily(_):
        with transaction(world, write=True) as database:
            return chat_energy.grant_daily(database, 1, 6, 4, limit=10)

    with ThreadPoolExecutor(max_workers=2) as workers:
        assert sorted(workers.map(spend, range(2))) == [False, True]
        assert sorted(workers.map(daily, range(2))) == [0, 4]
    with transaction(world) as database:
        assert chat_energy.balance(database, 1) == 5

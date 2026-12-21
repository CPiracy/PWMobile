"""Compare SQLite connection lifetimes on paired role reads and complete market purchases."""

import argparse
import json
import platform
import shutil
import sqlite3
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from math import ceil
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from threading import Barrier
from time import perf_counter_ns, process_time_ns

import sqlalchemy as sa
from sqlalchemy.orm import registry
from sqlalchemy.pool import QueuePool

from pwm.db import roles
from pwm.db.accounts import Accounts, Character, open_database
from pwm.db.query import run_ddl
from pwm.db.transaction import transaction
from pwm.game import global_market as market
from pwm.game.global_inventory import BAG_SCHEMA, BagItem, BagProfile, add_items
from pwm.game.global_mail import inbox, initialize_mail
from pwm.game.global_shop import WALLET_SCHEMA, wallet_balance


def seed(path, count):
    """Build a closed SQLite snapshot with one reserved stack per sale.

    Use character data from test_roles and the two-item listing from
    test_market. Scale balances and quota so the final lot is still available
    to both contenders. Reject seller delivery until the rollback trial ends.

    Args:
        path: New temporary SQLite file.
        count: Number of warmups and samples plus one disputed lot.

    Returns:
        The market rules, stand identifier and ordered reserved lots.
    """
    store = Accounts(path)
    gold = market.GOLD_INGOTS
    profile = market.MarketProfile(
        {2301: market.MarketItem(10, gold, 100, 800, -1)}, count, 0, 10, {gold: 200 * count + 600}
    )
    bag = BagProfile(4, {2301: BagItem(99, False)})
    lots = []
    try:
        store.upgrade()
        with transaction(store.engine, write=True) as db:
            for ddl in (roles.ROLE_SCHEMA, roles.STATS_SCHEMA, BAG_SCHEMA, WALLET_SCHEMA):
                run_ddl(db, ddl)
            market.initialize_market(db)
            initialize_mail(db)
            for role, name in enumerate(("First", "Another", "Last"), start=1):
                owner = "second" if role == 2 else "local"
                db.execute(sa.insert(Character).values(id=role, name=name, name_key=name.lower(), account_id=owner))
                roles.insert_role(db, role, (0, 1, 0, 0, 0), b"", (206.42, 323.463, 201.0), None, 11)
            roles.initialize_stats(
                db, 1, 0, dict(hp=49, max_hp=49, max_mp=61, strength=7, dexterity=9, vitality=8, magic=6)
            )
            stand = market.open_market(db, 1, "Supply", quota=20 * count)
            for _ in range(count):
                stack = add_items(db, 1, bag, 2301, 2)[0]
                lots.append(market.reserve(db, profile, 1, stack.guid, 100, 2, 999).lot)
            run_ddl(
                db,
                """CREATE TRIGGER reject_payout BEFORE INSERT ON global_mail WHEN NEW.role_id=1
                       BEGIN SELECT RAISE(ABORT, 'mail unavailable'); END""",
            )
        return profile, stand.id, lots
    finally:
        store.engine.dispose()


def queued(path):
    """Open the comparison engine with two reusable SQLite connections.

    Match Accounts' timeout, foreign keys and isolation. A connection can be
    checked out by a different thread after it is returned to the pool.

    Args:
        path: Private copy of the committed benchmark snapshot.

    Returns:
        The engine to dispose after the experiment.
    """

    def connect():
        """Open one SQLite connection for the comparison pool.

        Returns:
            A connection with named rows and foreign keys enabled.
        """
        db = sqlite3.connect(path, timeout=1, isolation_level=None, check_same_thread=False)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    return sa.create_engine(
        sa.URL.create("sqlite", database=str(path)),
        creator=connect,
        poolclass=QueuePool,
        pool_size=2,
        max_overflow=0,
        isolation_level="SERIALIZABLE",
    )


def measure(engines, operation, samples, warmup):
    """Measure paired calls in alternating order.

    Count SQL on the first warmup so event listeners add no work to timed
    calls. Alternate the leading pool to share ordering effects.

    Args:
        engines: Mapping from pool names to engines on identical snapshots.
        operation: Callable taking an engine and a zero-based trial index.
        samples: Positive number of measured calls per engine.
        warmup: Positive number of untimed calls per engine.

    Returns:
        Statement count, sequential throughput, elapsed and process CPU times per pool.

    Raises:
        AssertionError: An engine ran no SQL or the statement counts differed.
    """
    statements = Counter()

    def count_sql(conn, cursor, statement, params, context, many):
        """Count a cursor call before execution, including a failed insert.

        Args:
            conn: SQLAlchemy connection identifying the pool.
            cursor: DBAPI cursor supplied by the event.
            statement: SQL text used to exclude transaction starts.
            params: Bound values supplied by the event.
            context: SQLAlchemy execution context.
            many: Whether this event represents a batch.
        """
        if not statement.startswith("BEGIN"):
            statements[conn.engine] += 1

    for name, engine in engines.items():
        sa.event.listen(engine, "before_cursor_execute", count_sql)
        try:
            operation(engine, 0)
        finally:
            sa.event.remove(engine, "before_cursor_execute", count_sql)
    assert len(set(statements.values())) == 1 and len(statements) == len(engines)
    counts = {name: statements[engine] for name, engine in engines.items()}
    return time_calls(lambda name, index: operation(engines[name], index), counts, samples, warmup)


def time_calls(operation, counts, samples, warmup):
    """Rotate the first caller and omit the warmup from both clocks.

    Args:
        operation: Function accepting a method name and trial index.
        counts: Statement counts from the first untimed call per method.
        samples: Measured calls per method.
        warmup: Untimed calls including the statement count check.

    Returns:
        Statement counts, throughput, wall and process CPU timings.
    """
    timings = {name: [] for name in counts}
    cpu = {name: [] for name in counts}
    names = list(counts)
    for index in range(1, warmup + samples):
        names.append(names.pop(0))
        for name in names:
            cpu_start = process_time_ns()
            start = perf_counter_ns()
            operation(name, index)
            elapsed = (perf_counter_ns() - start) / 1e6
            cpu_ms = (process_time_ns() - cpu_start) / 1e6
            if index >= warmup:
                timings[name].append(elapsed)
                cpu[name].append(cpu_ms)
    return {
        name: {
            "sql": counts[name],
            "ops_per_second": round(1000 * samples / sum(values), 1),
            "median_ms": round(median(values), 4),
            "p95_ms": round(sorted(values)[ceil(samples * 0.95) - 1], 4),
            "cpu_median_ms": round(median(cpu[name]), 4),
            "cpu_p95_ms": round(sorted(cpu[name])[ceil(samples * 0.95) - 1], 4),
        }
        for name, values in timings.items()
    }


def count_reads(engine, read, trace):
    """Check that every warmup sends the same single SELECT to SQLite.

    Args:
        engine: NullPool engine used by the SQLAlchemy readers.
        read: Callable that checks one materialized result.
        trace: Trace buffer shared with the direct SQLite reader.

    Returns:
        Statement counts by reader.

    Raises:
        AssertionError: A reader used a different projection or query count.
    """

    def observe(connection, record):
        """Trace the first read on each SQLAlchemy connection.

        Args:
            connection: New SQLite connection.
            record: SQLAlchemy pool record.
        """
        connection.set_trace_callback(trace.append)

    assert isinstance(engine.pool, sa.pool.NullPool)
    counts = {}
    queries = set()
    sa.event.listen(engine, "connect", observe)
    try:
        for method in ("sqlite3", "core", "session", "orm"):
            trace.clear()
            read(method, 0)
            selects = [line.strip() for line in trace if line.lstrip().upper().startswith("SELECT")]
            counts[method] = len(selects)
            assert counts[method] == 1
            queries.update(selects)
    finally:
        sa.event.remove(engine, "connect", observe)
    assert len(queries) == 1
    return counts


def compare_reads(folder, samples, warmup):
    """Compare four readers of the same role projection on a temporary database.

    Args:
        folder: Empty directory for the snapshot.
        samples: Measured reads per method.
        warmup: Untimed reads per method.

    Returns:
        Projection size and timing summaries for four materialization paths.

    Raises:
        AssertionError: A reader returned different rows or executed extra queries.
    """
    path = folder / "reads.db"
    seed(path, 1)
    engine = Accounts(path).engine
    mapping = registry()
    with ExitStack() as stack:
        stack.callback(engine.dispose)
        stack.callback(mapping.dispose)
        with transaction(engine, write=True) as db:
            db.execute(sa.delete(roles.Stats).where(roles.Stats.character_id == 3))

        class Snapshot:
            """Map only the selected fields for the read-only ORM comparison."""

        query = roles._ROLES.where(Character.account_id == "local").order_by(Character.id)
        projection = query.subquery()
        mapping.map_imperatively(Snapshot, projection, primary_key=[projection.c.id])
        mapped = sa.select(Snapshot).from_statement(query)
        compiled = query.compile(engine)
        sql = str(compiled)
        parameters = tuple(compiled.params[name] for name in compiled.positiontup)
        fields = tuple(query.selected_columns.keys())
        expected = roles.list_roles(engine, "local")
        assert [row["id"] for row in expected] == [1, 3]
        assert expected[0]["hp"] == 49 and expected[1]["hp"] is None and expected[1]["level"] == 1

        def read(method, index):
            """Materialize and check the same ordered rows on a fresh connection.

            Args:
                method: Access path under test.
                index: Zero for the initial query-count check.
            """
            if method == "sqlite3":
                with closing(open_database(path)) as db, transaction(db):
                    if index == 0:
                        db.set_trace_callback(trace.append)
                    rows = [dict(row) for row in db.execute(sql, parameters)]
            elif method == "core":
                with engine.begin() as conn:
                    conn.exec_driver_sql("BEGIN")
                    rows = [dict(row) for row in conn.execute(query).mappings()]
            else:
                with transaction(engine) as session:
                    if method == "session":
                        rows = [dict(row) for row in session.execute(query).mappings()]
                    else:
                        rows = [{key: getattr(row, key) for key in fields} for row in session.scalars(mapped)]
            assert rows == expected

        trace = []
        counts = count_reads(engine, read, trace)
        results = time_calls(read, counts, samples, warmup)
        return {"rows": len(expected), "fields": len(fields), "methods": results}


def race(engine, buy, index):
    """Have two buyers compete for the last listing.

    Synchronize after checkout so both connections are held before either
    buyer requests the SQLite write lock.

    Args:
        engine: Engine with at least two available connections.
        buy: Purchase callback taking an engine, lot index and buyer ID.
        index: Position of the disputed lot in the fixture.

    Returns:
        The winning character ID.

    Raises:
        BrokenBarrierError: Both checkouts did not complete within five seconds.
        AssertionError: The market did not reject exactly one request.
    """
    barrier = Barrier(2, timeout=5)

    def meet(*args):
        """Wait for the other buyer before taking the write lock.

        Args:
            *args: Connection and pool metadata supplied by the checkout event.

        Raises:
            BrokenBarrierError: The other checkout did not arrive in time.
        """
        barrier.wait()

    sa.event.listen(engine, "checkout", meet)
    try:
        with ThreadPoolExecutor(2) as workers:
            outcomes = list(workers.map(lambda buyer: buy(engine, index, buyer), (2, 3)))
    finally:
        sa.event.remove(engine, "checkout", meet)
    assert outcomes.count((None, None)) == 1
    return next(sale.deal.buyer_id for owner, sale in outcomes if owner == 1)


def reopen(path, profile, stand, lots, winner=None):
    """Check market state with a new engine after closing the tested pool.

    Args:
        path: SQLite copy used by the measured operations.
        profile: Rules supplying the initial buyer balance.
        stand: Identifier of the seller's market.
        lots: Reserved stacks in their original order.
        winner: Buyer of the last lot, or None after the rollback trial.

    Returns:
        The number of verified sales.

    Raises:
        AssertionError: Stored deals, listings, quota, letters or balances differ
            from the expected committed or rolled-back state.
    """
    engine = Accounts(path).engine
    try:
        with transaction(engine) as db:
            deals = market.load_deals(db, stand)
            sold = len(lots) if winner else 0
            customers = [2] * (len(lots) - 1) + [winner] if winner else []
            expected = {lot.id: buyer for lot, buyer in zip(lots, customers)}
            assert len(deals) == sold and {deal.lot_id: deal.buyer_id for deal in deals} == expected
            assert market.load_lots(db, stand) == ([] if winner else lots)
            assert market.market_for_owner(db, 1).quota == 20 * (len(lots) - sold)
            payouts = inbox(db, 1, 1000)
            assert len(payouts) == sold and all(mail.bound_ingots == 180 for mail in payouts)
            gold = market.GOLD_INGOTS
            for buyer in (2, 3):
                purchases = customers.count(buyer)
                letters = inbox(db, buyer, 1000)
                assert len(letters) == purchases and all(
                    mail.item_id == 2301 and mail.quantity == 2 for mail in letters
                )
                initial = profile.starting_balances[gold]
                assert wallet_balance(db, buyer, gold, initial) == initial - 200 * purchases
            return sold
    finally:
        engine.dispose()


def benchmark(folder, samples, warmup):
    """Compare role reads and complete market purchases on cloned files.

    Keep database setup, reopening and contention outside the timed samples.
    Each scenario sees the same sequence of requests on both pools.

    Args:
        folder: Empty temporary directory for the seed and both copies.
        samples: Positive number of measured operations per scenario.
        warmup: Positive number of operations to discard before timing.

    Returns:
        Measurements, verified sale counts and winning buyer per pool.

    Raises:
        AssertionError: A pool, operation or persisted outcome differs from the fixture.
        BrokenBarrierError: The two buyers did not reach checkout together.
    """
    source = folder / "seed.db"
    profile, stand, lots = seed(source, samples + warmup + 1)

    def read(engine, index):
        """Read the first owner's two characters in creation order.

        Args:
            engine: Engine for this trial.
            index: Trial number, unused because every read selects the same owner.

        Raises:
            AssertionError: Any character field or the row order changed.
        """
        rows = roles.list_roles(engine, "local")
        assert rows == expected

    def buy(engine, index, buyer=2):
        """Request one complete purchase through the production market entry point.

        Args:
            engine: Engine for this trial.
            index: Position of the listing to buy.
            buyer: Purchasing character ID.

        Returns:
            The seller and purchase, or two None values for a rejected request.

        Raises:
            sqlite3.IntegrityError: The production engine reported rejected delivery.
            sqlalchemy.exc.IntegrityError: The comparison engine wrapped the same failure.
        """
        return market.purchase_from_engine(engine, profile, buyer, stand, lots[index].guid, 2, 1000)

    def rollback(engine, index):
        """Require the late seller delivery failure to reach the caller.

        Args:
            engine: Engine with the rejection trigger installed.
            index: Position of the listing to attempt.

        Raises:
            AssertionError: Delivery succeeded or raised a different integrity error.
        """
        try:
            buy(engine, index)
        except (sqlite3.IntegrityError, sa.exc.IntegrityError) as error:
            assert "mail unavailable" in str(error)
            return
        raise AssertionError("Seller mail failure was not propagated")

    def purchase(engine, index):
        """Check the committed sale and immediate seller payout.

        Args:
            engine: Engine with the rejection trigger removed.
            index: Position of the next listing to purchase.

        Raises:
            AssertionError: The seller, listing or payout did not match.
        """
        owner, sale = buy(engine, index)
        assert owner == 1 and sale.deal.lot_id == lots[index].id and sale.payout.bound_ingots == 180

    with ExitStack() as stack:
        engines = {}
        for name, factory in (("NullPool", lambda path: Accounts(path).engine), ("QueuePool", queued)):
            path = shutil.copyfile(source, folder / f"{name}.db")
            engines[name] = factory(path)
            stack.callback(engines[name].dispose)
            assert type(engines[name].pool).__name__ == name
        expected = roles.list_roles(engines["NullPool"], "local")
        assert [row["name"] for row in expected] == ["First", "Last"]
        results = {name: {} for name in engines}
        for operation in (read, rollback, purchase):
            measured = measure(engines, operation, samples, warmup)
            for name, engine in engines.items():
                results[name][operation.__name__] = measured[name]
                if operation is rollback:
                    engine.dispose()
                    results[name]["after_rollback"] = reopen(engine.url.database, profile, stand, lots)
                    with transaction(engine, write=True) as db:
                        run_ddl(db, "DROP TRIGGER reject_payout")
        for name, engine in engines.items():
            winner = race(engine, buy, -1)
            engine.dispose()
            results[name]["winner"] = winner
            results[name]["reopened_sales"] = reopen(engine.url.database, profile, stand, lots, winner)
        return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compare-reads", action="store_true", help="Compare SQLite, Core, Session and mapped reads")
    parser.add_argument("--samples", type=int, default=30)
    parser.add_argument("--warmup", type=int, default=5)
    args = parser.parse_args()
    if not __debug__:
        parser.error("Verification requires Python assertions")
    if not 1 <= args.samples <= 300:
        parser.error("--samples must be between 1 and 300")
    if not 1 <= args.warmup <= 30:
        parser.error("--warmup must be between 1 and 30")
    with TemporaryDirectory() as folder:
        mode, run = ("reads", compare_reads) if args.compare_reads else ("pools", benchmark)
        results = run(Path(folder), args.samples, args.warmup)
    print(
        json.dumps(
            {
                "samples": args.samples,
                "warmup": args.warmup,
                "system": platform.system(),
                "python": platform.python_version(),
                "sqlite": sqlite3.sqlite_version,
                "sqlalchemy": sa.__version__,
                mode: results,
            },
            indent=2,
        )
    )

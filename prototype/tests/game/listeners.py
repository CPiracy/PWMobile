"""Manage short-lived local servers in socket integration tests."""

from contextlib import contextmanager
from threading import Thread


@contextmanager
def running_listeners(*servers):
    """Serve test requests and join each listener before closing its database.

    Poll frequently so shutdown does not dominate short tests. Keep the
    production polling period and the order of listener shutdown unchanged.

    Args:
        *servers: Bound local servers owned by the calling test.

    Yields:
        Control to the client after the listener threads have started.
    """
    running = []
    try:
        for server in servers:
            worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
            worker.start()
            running.append((server, worker))
        yield
    finally:
        for server, worker in running:
            server.shutdown()
            worker.join()

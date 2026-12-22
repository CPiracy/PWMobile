"""Run installed-command tests in a private directory with disposable inputs."""

import os
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from queue import Empty, Queue
from threading import Thread

import pytest


@pytest.fixture
def installed_world(tmp_path):
    """Provide an isolated launcher for worlds with one or more listeners.

    Args:
        tmp_path: Working directory for the installed command and test inputs.

    Returns:
        Context manager factory for one invocation of pwm.
    """

    @contextmanager
    def launch(paths, *, listeners=2, options=(), **inputs):
        """Read the listener addresses and stop the process even if a probe fails.

        Args:
            paths: Documents inside the test directory in CLI order.
            listeners: Number of expected API, game and resource addresses.
            options: Additional command-line settings for this invocation.
            **inputs: Disposable input paths for this child only.

        Yields:
            Ordered addresses printed after successful startup.
        """
        executable = Path(sys.executable).with_name("pwm.exe" if os.name == "nt" else "pwm")
        command = [executable]
        for path in paths:
            command.extend(["--config", path.relative_to(tmp_path)])
        command.extend(options)
        env = os.environ.copy()
        for name in ("PWM_LAB_ACCESS_KEY", "PWM_CLIENT_CA_FILE", "PWM_CLIENT_FACTORS_FILE", "PYTHONPATH"):
            env.pop(name, None)
        env.update(inputs)
        with subprocess.Popen(command, cwd=tmp_path, env=env, stdout=subprocess.PIPE, text=True) as process:
            ready = Queue()

            def read_addresses():
                """Skip startup diagnostics and read until EOF even after the launcher exits on Windows."""
                addresses = []
                for line in process.stdout:
                    address = line.strip()
                    if address.startswith(("http://", "https://", "tcp://")):
                        addresses.append(address)
                        if len(addresses) == listeners:
                            break
                ready.put(addresses)
                for _ in process.stdout:
                    pass

            reader = Thread(target=read_addresses, daemon=True)
            reader.start()
            try:
                try:
                    addresses = ready.get(timeout=30)
                except Empty:
                    pytest.fail(f"Timed out waiting for pwm listeners, exit status {process.poll()}")
                assert len(addresses) == listeners, f"Missing pwm listeners: {addresses}. See captured stderr."
                yield addresses
            finally:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                reader.join(timeout=5)
                assert not reader.is_alive(), "The installed server did not close its output"

    return launch

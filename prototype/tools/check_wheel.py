"""Build the distribution and exercise the installed package outside the checkout."""

import argparse
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    """Check all runtime imports before installing pytest and testing both launch modes.

    The checkout adds development tools to sys.path. A temporary environment and a
    separate test directory prevent those tools from masking missing wheel files.

    Raises:
        subprocess.CalledProcessError: A build, installation or test command failed.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="New directory for the verified wheel and source distribution")
    args = parser.parse_args()
    with TemporaryDirectory() as directory:
        work = Path(directory)
        subprocess.run(["uv", "build", "--out-dir", work], cwd=ROOT, check=True)
        (wheel,) = work.glob("pwm-*.whl")
        env = work / "env"
        subprocess.run(["uv", "venv", env, "--python", sys.executable], cwd=work, check=True)
        python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        install = ["uv", "pip", "install", "--python", python]
        subprocess.run([*install, wheel], cwd=work, check=True)
        subprocess.run(
            [
                python,
                "-I",
                "-B",
                "-c",
                "import importlib, pkgutil, pwm\n"
                "for module in pkgutil.walk_packages(pwm.__path__, 'pwm.'):\n"
                "    importlib.import_module(module.name)",
            ],
            cwd=work,
            check=True,
        )
        packages = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))["package"]
        version = next(package["version"] for package in packages if package["name"] == "pytest")
        subprocess.run([*install, f"pytest=={version}"], cwd=work, check=True)
        tests = [
            "test_server.py",
            "test_startup.py",
            "test_config_cli.py",
            "api/test_client_api.py",
            "config/test_craft.py",
            "config/test_installed_world.py",
            "db/test_accounts.py",
            "protocol/test_auction_messages.py",
            "protocol/test_mission_messages.py",
            "protocol/test_registry.py",
            "protocol/test_shop_messages.py",
        ]
        for name in (*tests, "game/loopback_client.py", "conftest.py"):
            (work / name).parent.mkdir(exist_ok=True)
            shutil.copyfile(ROOT / "tests" / name, work / name)
        examples = Path("config/examples")
        (work / examples).mkdir()
        for name in ("virtual-trade-test.toml", "synthetic-acceptance-test.toml"):
            shutil.copyfile(ROOT / examples / name, work / examples / name)
        fixture = Path("protocol/fixture_fields.py")
        shutil.copyfile(ROOT.parent / "experiments" / fixture, work / fixture)
        subprocess.run(
            [python, "-I", "-B", "-m", "pytest", "-q", "-o", "pythonpath=. game", *tests],
            cwd=work,
            env={**os.environ, "PYTHONPATH": "", "PATH": os.pathsep.join((str(python.parent), os.environ["PATH"]))},
            check=True,
        )
        if args.output is not None:
            (source,) = work.glob("pwm-*.tar.gz")
            args.output.mkdir(parents=True)
            for artifact in (wheel, source):
                shutil.copyfile(artifact, args.output / artifact.name)


if __name__ == "__main__":
    main()

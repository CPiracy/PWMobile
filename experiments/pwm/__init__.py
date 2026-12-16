"""Expose the source package when running an experiment directly from the checkout."""

from pathlib import Path

__path__ = [str(Path(__file__).resolve().parents[2] / "prototype" / "src" / "pwm")]

"""Check the Normal Heavenfall Tower entry on local Global POLE grids."""

import argparse
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "prototype/tests/game"))
from test_heavenfall import HeavenfallEntry


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--terrain", type=Path, required=True, help="Local Map directory containing the POLE files")
    HeavenfallEntry.terrain = parser.parse_args().terrain
    unittest.main(argv=[__file__], verbosity=2)

import struct
import unittest

from inspect_poles import read_poles


HEADER = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.0, 0.5, 18.0, 2, 1)
GRID = (struct.pack("<IBBHHHH", 17, 1, 1, 243, 181, 198, 155)
        + struct.pack("<IBB", 0, 0, 0))
REGIONS = (struct.pack("<ii", 3, 2)
           + struct.pack("<IhhBBHH", 4, 0, 0, 1, 0, 203, 191)
           + struct.pack("<IhhBB", 4, 1, 0, 0, 0)
           + struct.pack("<ii", 7, 0))


class ReadPolesTest(unittest.TestCase):
    def test_reads_grid_and_regions(self):
        result = read_poles(HEADER + GRID + REGIONS)
        self.assertEqual(result["grid"], [2, 1])
        self.assertEqual(result["step"], 0.5)
        self.assertEqual(result["populated_cells"], 1)
        self.assertEqual(result["grid_intervals"], 2)
        self.assertEqual(result["extra_grid_intervals"], 1)
        self.assertEqual(result["regions"], 2)
        self.assertEqual(result["region_cells"], 2)
        self.assertEqual(result["region_intervals"], 1)

    def test_accepts_grid_without_regions(self):
        self.assertEqual(read_poles(HEADER + GRID)["regions"], 0)

    def test_rejects_malformed_bounds(self):
        cases = {
            "header": HEADER[:12],
            "version": HEADER[:4] + struct.pack("<I", 3) + HEADER[8:] + GRID,
            "grid dimensions": HEADER[:24] + struct.pack("<ii", 0, 1) + GRID,
            "grid cells": HEADER + GRID[:-1],
            "region header": HEADER + GRID + REGIONS[:5],
            "region cell count": HEADER + GRID + struct.pack("<ii", 3, -1),
            "region intervals": HEADER + GRID + struct.pack("<ii", 3, 1)
            + struct.pack("<IhhBB", 4, 0, 0, 1, 0),
        }
        for description, payload in cases.items():
            with self.subTest(description=description):
                with self.assertRaises(ValueError):
                    read_poles(payload)


if __name__ == "__main__":
    unittest.main()

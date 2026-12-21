import struct
import unittest

from pwm.game.navigation import PoleGrid, read_poles, wire_height

HEADER = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.0, 0.5, 18.0, 2, 1)
GRID = struct.pack("<IBBHHHH", 17, 1, 1, 243, 181, 198, 155) + struct.pack("<IBB", 0, 0, 0)
REGIONS = (
    struct.pack("<ii", 3, 2)
    + struct.pack("<IhhBBHH", 4, 0, 0, 1, 0, 203, 191)
    + struct.pack("<IhhBB", 4, 1, 0, 0, 0)
    + struct.pack("<ii", 7, 0)
)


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
            "region intervals": HEADER + GRID + struct.pack("<ii", 3, 1) + struct.pack("<IhhBB", 4, 0, 0, 1, 0),
        }
        for description, payload in cases.items():
            with self.subTest(description=description):
                with self.assertRaises(ValueError):
                    read_poles(payload)

    def test_grounded_diagonal_step_checks_support_between_endpoints(self):
        header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.0, 1.0, 98.0, 2, 2)
        platform = struct.pack("<IBBHH", 0, 1, 0, 8552, 8490)
        gap = struct.pack("<IBBHHHH", 0, 2, 0, 7526, 7500, 9786, 9760)
        start, end = (0.8088, 85.52, 0.9033), (0.3321, 85.52, 0.3460)
        for intermediate, expected in ((platform, True), (gap, False)):
            with self.subTest(supported=expected):
                grid = PoleGrid(header + platform + intermediate + platform + platform)
                self.assertTrue(grid.on_surface(start))
                self.assertTrue(grid.on_surface(end))
                self.assertEqual(grid.supports_grounded_move(start, end), expected)

    def test_short_cell_crossing_and_corner_contact_in_both_directions(self):
        """Check contact on a diagonal through dry, wet and unsupported cells."""
        header = struct.pack("<4sI4fii", b"POLE", 2, 1.0, 3.0, 3.0, 100.0, 3, 3)
        land = struct.pack("<IBBHH", 0, 1, 0, 10000, 0)
        empty = struct.pack("<IBB", 0, 0, 0)
        water = struct.pack("<IBBHH", 0, 0, 1, 10000, 9600)
        cases = (
            ((0.1, 100, 0.1), (2.9, 100, 2.89999), False),
            ((0.25, 100, 0.25), (2.75, 100, 2.75), True),
            ((0.1, 100, 0.2), (2.8, 100, 2.6), True),
        )
        for sector in (empty, water):
            grid = PoleGrid(header + land * 3 + sector + land * 5)
            for start, end, touches_corner in cases:
                for a, b in ((start, end), (end, start)):
                    with self.subTest(start=a, end=b, water=sector == water):
                        self.assertEqual(grid.supports_grounded_move(a, b), touches_corner)
                        self.assertEqual(
                            grid.supports_grounded_move(a, b, allow_swim=True), touches_corner or sector == water
                        )

    def test_diagonal_skips_the_cell_touched_only_by_a_corner(self):
        """Neither direction of a descending diagonal visits the side cell."""
        header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.0, 1.0, 10.0, 2, 2)
        empty = struct.pack("<IBB", 0, 0, 0)
        high = struct.pack("<IBBHH", 0, 1, 0, 320, 200)
        low = struct.pack("<IBBHH", 0, 1, 0, 280, 200)
        grid = PoleGrid(header + empty + low + high + empty)
        start, end = (0.75, 3.2, 0.25), (0.25, 2.8, 0.75)
        for a, b in ((start, end), (end, start)):
            self.assertTrue(grid.supports_grounded_move(a, b))
            self.assertFalse(grid.supports_grounded_move(a, (b[0], b[1], b[2] + 0.01)))

    def test_ground_contact_accepts_wire_edges_and_rejects_the_next_float(self):
        """Keep both ends of a horizontal step on the same closed height interval."""
        header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.0, 0.5, 400.0, 2, 1)
        for surface, direction in ((31467, 1), (28577, -1)):
            grid = PoleGrid(header + struct.pack("<IBBHH", 0, 1, 0, surface, 100) * 2)
            limit = surface / 100 + direction * grid.step
            (bits,) = struct.unpack("<I", struct.pack("<f", limit))
            (edge,) = struct.unpack("<f", struct.pack("<I", bits))
            (outside,) = struct.unpack("<f", struct.pack("<I", bits + direction))
            with self.subTest(limit=limit):
                self.assertGreater((edge - limit) * direction, 0)
                self.assertTrue(grid.on_surface((0.25, limit, 0.25)))
                self.assertTrue(grid.on_surface((0.25, edge, 0.25)))
                self.assertFalse(grid.on_surface((0.25, outside, 0.25)))
                self.assertEqual(grid.resolve_entry((0.25, edge, 0.25)), (0.25, surface / 100, 0.25))
                with self.assertRaisesRegex(ValueError, "differs"):
                    grid.resolve_entry((0.25, outside, 0.25))
                self.assertTrue(grid.allows_walk((0.25, edge, 0.25)))
                self.assertEqual(grid.allows_walk((0.25, outside, 0.25)), direction > 0)
                for swim in (True, False):
                    self.assertTrue(
                        grid.supports_grounded_move((0.25, edge, 0.25), (0.75, edge, 0.25), allow_swim=swim)
                    )

    def test_downhill_crossing_checks_the_interpolated_height_at_wire_precision(self):
        """Keep a supported slope traversable after the destination is encoded for TCP."""
        header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.5, 0.5, 400.0, 3, 1)
        cells = b"".join(struct.pack("<IBBHH", 0, 1, 0, y, y - 50) for y in (30175, 30093, 30047))
        grid = PoleGrid(header + cells)
        start = (0.25, 301.75, 0.25)
        (bits,) = struct.unpack("<I", struct.pack("<f", 300.47))
        for offset, accepted in ((0, True), (2, False)):
            (height,) = struct.unpack("<f", struct.pack("<I", bits + offset))
            end = (1.25, height, 0.25)
            for origin, target in ((start, end), (end, start)):
                with self.subTest(offset=offset, origin=origin):
                    self.assertEqual(grid.supports_grounded_move(origin, target), accepted)

    def test_swimming_includes_wire_rounded_edges_but_not_adjacent_floats(self):
        """Accept each boundary encoded as a client float without adding a tolerance band."""
        header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.0, 0.5, 400.0, 2, 1)
        water = struct.pack("<IBBHH", 0, 0, 1, 31467, 31356)
        grid = PoleGrid(header + water * 2)
        for height, direction in ((314.67, 1), (313.56, -1)):
            (bits,) = struct.unpack("<I", struct.pack("<f", height))
            (edge,) = struct.unpack("<f", struct.pack("<I", bits))
            (outside,) = struct.unpack("<f", struct.pack("<I", bits + direction))
            with self.subTest(height=height):
                self.assertTrue(grid.in_water((0.25, height, 0.25)))
                self.assertTrue(grid.in_water((0.25, edge, 0.25)))
                self.assertFalse(grid.in_water((0.25, outside, 0.25)))
                self.assertTrue(grid.supports_grounded_move((0.25, edge, 0.25), (0.75, edge, 0.25), allow_swim=True))

    def test_vertical_ground_move_cannot_switch_exact_floors(self):
        """Keep stationary ground corrections and horizontal walking on each confirmed floor."""
        dry = struct.pack("<IBBHHHH", 0, 2, 0, 100, 0, 140, 120)
        water_above = struct.pack("<IBBHHHHHH", 0, 2, 1, 100, 0, 140, 120, 250, 200)
        lower, upper = (0.25, 1.0, 0.25), (0.25, wire_height(1.4), 0.25)
        for cell in (dry, water_above):
            grid = PoleGrid(HEADER + cell * 2)
            for start, end in ((lower, upper), (upper, lower)):
                with self.subTest(water_above=cell == water_above, start=start, end=end):
                    self.assertTrue(grid.on_surface(start))
                    self.assertTrue(grid.on_surface(end))
                    self.assertFalse(grid.supports_grounded_move(start, end))
                    self.assertFalse(grid.supports_grounded_move(start, end, allow_swim=True))
                    adjusted = (start[0], wire_height(start[1] + 0.01), start[2])
                    neighbor = (0.75, start[1], start[2])
                    self.assertTrue(grid.supports_grounded_move(start, adjusted))
                    self.assertTrue(grid.supports_grounded_move(adjusted, start))
                    self.assertTrue(grid.supports_grounded_move(start, neighbor))
                    self.assertTrue(grid.supports_grounded_move(neighbor, start))

    def test_crossing_a_thin_floor_is_blocked_inside_a_layered_cell(self):
        """Keep diagonal and partial steps from crossing an independent solid platform."""
        low, high = (0.25, 1.07, 0.25), (0.37, 1.36, 0.33)
        floor, platform = (100, 0), (140, 120)
        for liquid in ((), ((300, 75),)):
            for surfaces in ((floor, platform), (platform, floor)):
                cell = struct.pack("<IBB", 0, 2, len(liquid))
                cell += b"".join(struct.pack("<HH", *span) for span in (*surfaces, *liquid))
                grid = PoleGrid(HEADER + cell * 2)
                for start, end in ((low, high), (high, low)):
                    with self.subTest(water=bool(liquid), start=start, surfaces=surfaces):
                        self.assertFalse(grid.supports_grounded_move(start, end, allow_swim=True))
                        self.assertFalse(grid.supports_grounded_move(start, end))
                        adjusted = (start[0] + 0.01, start[1] + 0.015, start[2])
                        self.assertTrue(grid.supports_grounded_move(start, adjusted))
                seam = (0.25, wire_height(1.2), 0.25)
                for start, end in ((low, high), (high, low)):
                    self.assertFalse(
                        grid.supports_grounded_move(start, seam, allow_swim=True)
                        and grid.supports_grounded_move(seam, end, allow_swim=True)
                    )

    def test_water_under_a_thin_platform_cannot_bypass_it_in_two_steps(self):
        """Keep swimmers in the lower pool when water ends at the underside of an upper walk."""
        low, seam, high = (0.25, 1.1, 0.25), (0.28, 1.32, 0.25), (0.27, wire_height(1.4), 0.25)
        for floor in ((), ((100, 50),)):
            wet = struct.pack("<IBB", 0, len(floor) + 1, 1)
            wet += b"".join(struct.pack("<HH", *span) for span in (*floor, (140, 135), (225, 75)))
            grid = PoleGrid(HEADER + wet * 2)
            for start, end in ((low, seam), (seam, low)):
                self.assertTrue(grid.in_water(start))
                self.assertTrue(grid.in_water(end))
                self.assertTrue(grid.supports_grounded_move(start, end, allow_swim=True))
            for start, end in ((seam, high), (high, seam)):
                with self.subTest(floor=floor, start=start):
                    self.assertFalse(grid.supports_grounded_move(start, end, allow_swim=True))

    def test_vertical_swimming_requires_continuous_support_across_layers(self):
        """A narrow dry gap between layers blocks both ascent and descent."""
        start, end = (0.25, 2.0, 0.25), (0.25, 3.0, 0.25)
        for bed, allowed in ((249, True), (250, True), (251, False)):
            upper = struct.pack("<HH", 310, bed)
            for lower in (struct.pack("<IBBHH", 0, 1, 1, 200, 150), struct.pack("<IBBHH", 0, 0, 2, 250, 150)):
                cell = lower + upper
                grid = PoleGrid(HEADER + cell * 2)
                for a, b in ((start, end), (end, start)):
                    with self.subTest(bed=bed, start=a, lower=lower):
                        self.assertEqual(grid.supports_grounded_move(a, b, allow_swim=True), allowed)

    def test_submerged_platform_separates_water_above_and_below_it(self):
        floor, platform, water = (150, 0), (350, 220), (500, 125)
        below, inside, above = (0.25, 1.8, 0.25), (0.25, 2.7, 0.25), (0.25, 4.0, 0.25)
        for solids in ((floor, platform), (platform, floor)):
            with self.subTest(solids=solids):
                cell = struct.pack("<IBB", 0, 2, 1)
                cell += b"".join(struct.pack("<HH", *span) for span in (*solids, water))
                grid = PoleGrid(HEADER + cell * 2)
                self.assertFalse(grid.in_water(inside))
                for start, end in ((below, above), (above, below)):
                    self.assertTrue(grid.in_water(start))
                    self.assertFalse(grid.supports_grounded_move(start, end, allow_swim=True))
                    self.assertTrue(grid.supports_grounded_move(start, (0.75, start[1], 0.25), allow_swim=True))

    def test_swimming_stays_between_the_surface_and_solid_bed(self):
        wet = struct.pack("<IBBHHHH", 0, 1, 1, 200, 150, 390, 175)
        dry = struct.pack("<IBBHH", 0, 1, 0, 200, 150)
        grid = PoleGrid(HEADER + wet + dry)
        surface, submerged = (0.25, 3.9, 0.25), (0.25, 2.55, 0.25)
        self.assertFalse(grid.supports_grounded_move(surface, submerged))
        self.assertTrue(grid.supports_grounded_move(surface, submerged, allow_swim=True))
        for position in ((0.25, 1.75, 0.25), (0.25, 3.91, 0.25), (0.75, 2.55, 0.25)):
            with self.subTest(position=position):
                self.assertFalse(grid.in_water(position))
        self.assertFalse(grid.supports_grounded_move(surface, (0.75, 3.9, 0.25), allow_swim=True))

    def test_recovery_requires_an_exact_wire_height_among_multiple_floors(self):
        """Use the same exact height match for an authored hint and a saved float32 coordinate."""
        layered = struct.pack("<IBBHHHH", 0, 2, 0, 243, 181, 417, 376)
        empty = struct.pack("<IBB", 0, 0, 0)
        grid = PoleGrid(HEADER + layered + empty)
        for height in (2.43, 4.17):
            (bits,) = struct.unpack("<I", struct.pack("<f", height))
            for hint in (height, wire_height(height)):
                with self.subTest(height=height, hint=hint):
                    self.assertEqual(grid.resolve_entry((0.25, hint, 0.25), recovery=True), (0.25, height, 0.25))
            for offset in (-1, 1):
                (neighbor,) = struct.unpack("<f", struct.pack("<I", bits + offset))
                with self.subTest(height=height, neighbor=neighbor):
                    with self.assertRaises(ValueError):
                        grid.resolve_entry((0.25, neighbor, 0.25), recovery=True)
        with self.assertRaises(ValueError):
            grid.resolve_entry((0.25, 3.3, 0.25), recovery=True)

    def test_derives_entry_height_only_for_an_unambiguous_base_surface(self):
        empty = struct.pack("<IBB", 0, 0, 0)
        single = struct.pack("<IBBHH", 0, 1, 0, 243, 181)
        layered = struct.pack("<IBBHHHH", 0, 2, 0, 243, 181, 417, 376)
        regional = struct.pack("<iiIhhBxHH", 7, 1, 14, 1, 1, 1, 310, 287)
        point = (0.25, 2.5, 0.25)
        self.assertEqual(PoleGrid(HEADER + single + empty).resolve_entry(point), (0.25, 2.43, 0.25))
        layer_grid = PoleGrid(HEADER + layered + empty)
        for expected in (2.43, 4.17):
            with self.subTest(expected=expected):
                (entry_y,) = struct.unpack("<f", struct.pack("<f", expected))
                self.assertEqual(layer_grid.resolve_entry((0.25, entry_y, 0.25)), (0.25, expected, 0.25))
        cases = (
            (single + empty, (1.0, 2.5, 0.25), "outside"),
            (single + empty, (0.75, 2.5, 0.25), "no base surface"),
            (single + empty, (0.25, 4.0, 0.25), "differs"),
            (layered + empty, point, "multiple base surfaces"),
            (layered + empty, (0.25, 4.16999, 0.25), "multiple base surfaces"),
            (GRID, point, "additional navigation"),
            (single + empty + regional, point, "additional navigation"),
            (layered + empty + regional, (0.25, 4.17, 0.25), "additional navigation"),
        )
        for grid, target, reason in cases:
            with self.subTest(target=target, reason=reason):
                with self.assertRaisesRegex(ValueError, reason):
                    PoleGrid(HEADER + grid).resolve_entry(target)


if __name__ == "__main__":
    unittest.main()

"""Coverage and blending for the anti-aliased sprites. No network."""

import unittest
import tkinter as tk

from deskwidgets import theme
from deskwidgets.sprites import blend, circle, disk_coverage, ring_coverage, round_coverage, rounded_rect


class CoverageTests(unittest.TestCase):
    def test_disk_centre_is_full_and_outside_is_empty(self):
        self.assertEqual(disk_coverage(12, 12, 24), 1)
        self.assertEqual(disk_coverage(0, 0, 24), 0)

    def test_disk_edge_is_partial(self):
        partial = [
            disk_coverage(x, y, 24)
            for y in range(24)
            for x in range(24)
            if 0 < disk_coverage(x, y, 24) < 1
        ]
        self.assertTrue(partial)

    def test_ring_centre_is_empty_and_stroke_is_covered(self):
        self.assertEqual(ring_coverage(16, 16, 32, 4), 0)
        covered = [
            ring_coverage(x, y, 32, 4)
            for y in range(32)
            for x in range(32)
        ]
        self.assertTrue(any(value == 1 for value in covered))
        self.assertTrue(any(0 < value < 1 for value in covered))

    def test_rounded_rect_centre_is_full_and_corner_is_empty(self):
        self.assertEqual(round_coverage(40, 16, 80, 32, 16), 1)
        self.assertEqual(round_coverage(0, 0, 80, 32, 16), 0)
        partial = [
            round_coverage(x, y, 80, 32, 16)
            for y in range(8)
            for x in range(8)
            if 0 < round_coverage(x, y, 80, 32, 16) < 1
        ]
        self.assertTrue(partial)

    def test_blend_maps_ends_to_bg_and_fill(self):
        self.assertEqual(blend(0, "#E24B4A", "#FFFFFF"), (255, 255, 255))
        self.assertEqual(blend(1, "#E24B4A", "#FFFFFF"), (0xE2, 0x4B, 0x4A))
        mid = blend(0.5, "#000000", "#FFFFFF")
        self.assertEqual(mid, (128, 128, 128))


class ImageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tk.Tk()
        cls.root.withdraw()

    @classmethod
    def tearDownClass(cls):
        cls.root.destroy()

    def test_rendered_circle_matches_coverage(self):
        image = circle(24, "#E24B4A", "#FFFFFF")
        self.assertEqual(_pixel(image, 12, 12), (0xE2, 0x4B, 0x4A))
        self.assertEqual(_pixel(image, 0, 0), (255, 255, 255))
        blended = [
            _pixel(image, x, y)
            for y in range(24)
            for x in range(24)
            if _pixel(image, x, y) not in ((0xE2, 0x4B, 0x4A), (255, 255, 255))
        ]
        self.assertTrue(blended)
        again = circle(24, "#e24b4a", "#ffffff")
        self.assertIs(again, image)

    def test_pill_title_and_details_do_not_meet(self):
        fonts = theme.Fonts(self.root, 2.0)
        title_line = fonts.pill_title.metrics("linespace")
        time_line = fonts.event.metrics("linespace")
        title_top, time_top = theme.pill_text_tops(title_line, 2.0)
        self.assertGreaterEqual(time_top, title_top + title_line)
        self.assertLessEqual(time_top + time_line, theme.px(44, 2.0))

    def test_a_pill_sprite_is_fast_and_matches_the_slow_coverage(self):
        import time

        started = time.perf_counter()
        pill = rounded_rect(576, 80, 12, "#2A3F55", "#1C1C1E")
        self.assertLess(time.perf_counter() - started, 0.05)
        small = rounded_rect(40, 20, 6, "#1D1D1F", "#FFFFFF")
        for y in range(20):
            for x in range(40):
                expected = blend(round_coverage(x, y, 40, 20, 6), "#1D1D1F", "#FFFFFF")
                self.assertEqual(_pixel(small, x, y), expected)
        self.assertEqual(_pixel(pill, 288, 40), (0x2A, 0x3F, 0x55))

    def test_each_theme_keeps_its_own_sprite(self):
        theme.apply("light")
        try:
            light = circle(12, "#FF453A", theme.CARD)
            self.assertEqual(_pixel(light, 0, 0), (255, 255, 255))
            theme.apply("dark")
            dark = circle(12, "#FF453A", theme.CARD)
            self.assertIsNot(light, dark)
            self.assertEqual(_pixel(dark, 0, 0), (0x1C, 0x1C, 0x1E))
            self.assertEqual(_pixel(light, 0, 0), (255, 255, 255))
        finally:
            theme.apply("light")

    def test_rendered_pill_centre_and_corner(self):
        image = rounded_rect(80, 32, 16, "#1D1D1F", "#FFFFFF")
        self.assertEqual(_pixel(image, 40, 16), (0x1D, 0x1D, 0x1F))
        self.assertEqual(_pixel(image, 0, 0), (255, 255, 255))


def _pixel(image, x, y):
    value = image.get(x, y)
    if isinstance(value, str):
        return tuple(int(part) for part in value.split())
    return tuple(int(part) for part in value)

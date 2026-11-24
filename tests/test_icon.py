"""The tray icon's pixels and the ICO file. No Pillow, no network."""

import os
import struct
import unittest

from tools.make_icon import SIZES, icon_path, layout, render, write_ico

RED = (0xE2, 0x4B, 0x4A)
WHITE = (0xFF, 0xFF, 0xFF)
GREY = (0x6E, 0x6E, 0x73)


class IconTests(unittest.TestCase):
    def test_the_picture_is_a_calendar(self):
        size = 32
        pixels = render(size)
        inset, side, _radius, band, line_x, line_y, length, thick, gap = layout(size)

        def at(x, y):
            return pixels[y * size + x]

        self.assertEqual(at(0, 0)[3], 0)
        red_x = inset + side // 2
        red_y = inset + band // 2
        self.assertEqual(at(red_x, red_y)[:3], RED)
        self.assertEqual(at(red_x, red_y)[3], 255)
        grey_x = inset + line_x + length // 2
        grey_y = inset + line_y + thick // 2
        self.assertEqual(at(grey_x, grey_y)[:3], GREY)
        second = inset + line_y + thick + gap + thick // 2
        self.assertEqual(at(grey_x, second)[:3], GREY)
        white_y = inset + line_y + thick + gap + thick + 2
        self.assertLess(white_y, inset + side)
        self.assertEqual(at(grey_x, white_y)[:3], WHITE)

    def test_committed_file_matches_the_script(self):
        import tempfile

        images = [(size, render(size)) for size in SIZES]
        with tempfile.TemporaryDirectory() as folder:
            fresh = os.path.join(folder, "tray.ico")
            write_ico(fresh, images)
            with open(fresh, "rb") as handle:
                expected = handle.read()
        with open(icon_path(), "rb") as handle:
            committed = handle.read()
        self.assertEqual(committed, expected)
        _reserved, kind, count = struct.unpack_from("<HHH", committed, 0)
        self.assertEqual((kind, count), (1, 6))
        sizes = []
        for index in range(6):
            width, height = struct.unpack_from("<BB", committed, 6 + 16 * index)
            sizes.append((width, height))
        self.assertEqual(sizes, [(size, size) for size in SIZES])

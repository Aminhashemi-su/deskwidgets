"""Draw assets/tray.ico. Pure Python: 4× coverage, then the ICO bytes. No Pillow.

The picture is a small calendar: a rounded square, a red top band, a white
body, and two short grey lines. Sizes are 16, 20, 24, 32, 40 and 48.
"""

import os
import struct

SIZES = (16, 20, 24, 32, 40, 48)
RED = (0xE2, 0x4B, 0x4A)
WHITE = (0xFF, 0xFF, 0xFF)
GREY = (0x6E, 0x6E, 0x73)


def layout(size):
    """Integer geometry for one icon size. The origin is the square's top-left."""
    inset = max(1, int(round(size * 0.06)))
    side = size - 2 * inset
    radius = max(2, int(round(side * 0.22)))
    band = max(3, int(round(side * 0.30)))
    thick = max(1, int(round(side * 0.07)))
    gap = max(1, int(round(side * 0.10)))
    length = max(4, int(round(side * 0.50)))
    if length > side - 2:
        length = side - 2
    body = side - band
    pair = thick * 2 + gap
    if pair > body - 1:
        thick = 1
        gap = 1
        pair = 3
    line_y = band + (body - pair) // 2
    line_x = (side - length) // 2
    return inset, side, radius, band, line_x, line_y, length, thick, gap


def render(size):
    """Row-major RGBA pixels, top to bottom. Alpha is the 4× coverage of the square."""
    inset, side, radius, band, line_x, line_y, length, thick, gap = layout(size)
    pixels = []
    for y in range(size):
        for x in range(size):
            reds = greens = blues = inside = 0
            for sx, sy in _samples(x, y):
                colour = _sample(
                    sx, sy, inset, side, radius, band, line_x, line_y, length, thick, gap
                )
                if colour is None:
                    continue
                reds += colour[0]
                greens += colour[1]
                blues += colour[2]
                inside += 1
            if inside == 0:
                pixels.append((0, 0, 0, 0))
            else:
                pixels.append((reds // inside, greens // inside, blues // inside, (inside * 255) // 16))
    return pixels


def write_ico(path, images):
    """Write an ICO. `images` is (size, rgba pixels) in the order they should be stored."""
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    blobs = [_dib(size, pixels) for size, pixels in images]
    header = struct.pack("<HHH", 0, 1, len(blobs))
    entries = []
    offset = 6 + 16 * len(blobs)
    for (size, _pixels), blob in zip(images, blobs):
        stored = 0 if size >= 256 else size
        entries.append(struct.pack("<BBBBHHII", stored, stored, 0, 0, 1, 32, len(blob), offset))
        offset += len(blob)
    with open(path, "wb") as handle:
        handle.write(header)
        for entry in entries:
            handle.write(entry)
        for blob in blobs:
            handle.write(blob)


def icon_path():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(root, "assets", "tray.ico")


def main():
    images = [(size, render(size)) for size in SIZES]
    write_ico(icon_path(), images)


def _dib(size, pixels):
    """BITMAPINFOHEADER, bottom-up premultiplied BGRA, and a zero AND mask."""
    header = struct.pack(
        "<IiiHHIIiiII",
        40,
        size,
        size * 2,
        1,
        32,
        0,
        size * size * 4,
        0,
        0,
        0,
        0,
    )
    xor = bytearray()
    for y in range(size - 1, -1, -1):
        row = y * size
        for x in range(size):
            red, green, blue, alpha = pixels[row + x]
            xor.extend(
                (
                    blue * alpha // 255,
                    green * alpha // 255,
                    red * alpha // 255,
                    alpha,
                )
            )
    stride = ((size + 31) // 32) * 4
    return header + bytes(xor) + bytes(stride * size)


def _sample(sx, sy, inset, side, radius, band, line_x, line_y, length, thick, gap):
    lx = sx - inset
    ly = sy - inset
    if not _in_round(lx, ly, side, side, radius):
        return None
    if ly < band:
        return RED
    if _in_line(lx, ly, line_x, line_y, length, thick):
        return GREY
    if _in_line(lx, ly, line_x, line_y + thick + gap, length, thick):
        return GREY
    return WHITE


def _in_line(lx, ly, x, y, length, thick):
    return x <= lx < x + length and y <= ly < y + thick


def _in_round(sx, sy, width, height, radius):
    radius = min(float(radius), width / 2, height / 2)
    cx = min(max(sx, radius), width - radius)
    cy = min(max(sy, radius), height - radius)
    return (sx - cx) ** 2 + (sy - cy) ** 2 <= radius * radius


def _samples(x, y):
    for i in range(4):
        for j in range(4):
            yield x + (i + 0.5) / 4, y + (j + 0.5) / 4


if __name__ == "__main__":
    main()

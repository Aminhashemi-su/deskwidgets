"""Generate MSIX and Microsoft Store PNG assets from tools/make_icon.py (pure Python, no Pillow)."""

import os
import struct
import zlib

from tools.make_icon import render

MSIX_ASSETS = (
    ("StoreLogo.png", 50, 50, 44),
    ("Square44x44Logo.png", 44, 44, 40),
    ("Square150x150Logo.png", 150, 150, 96),
    ("Wide310x150Logo.png", 310, 150, 96),
    ("StoreListingLogo300.png", 300, 300, 220),
)

# Widgets board icon. Picker screenshots come from tools/make_widget_screenshots.py; this
# script only writes icon placeholders when they are missing.
WIDGET_ICON = ("Icon.png", 64, 64, 56)
WIDGET_SCREENSHOTS = tuple(
    f"{kind}{mode}.png" for kind in ("Agenda", "Todo", "Month") for mode in ("Light", "Dark")
)


def _chunk(kind, data):
    body = kind + data
    crc = zlib.crc32(body) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + body + struct.pack(">I", crc)


def write_png(path, width, height, rgba_pixels):
    """Write an RGBA PNG from row-major (r, g, b, a) tuples."""
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    raw = bytearray()
    for y in range(height):
        raw.append(0)  # filter type 0 (None)
        row = y * width
        for x in range(width):
            raw.extend(rgba_pixels[row + x])
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(raw), level=9)
    with open(path, "wb") as handle:
        handle.write(b"\x89PNG\r\n\x1a\n")
        handle.write(_chunk(b"IHDR", ihdr))
        handle.write(_chunk(b"IDAT", idat))
        handle.write(_chunk(b"IEND", b""))


def center_icon(width, height, icon_size):
    """Render the calendar icon at `icon_size` centered on a transparent width x height canvas."""
    icon = render(icon_size)
    canvas = [(0, 0, 0, 0)] * (width * height)
    ox = (width - icon_size) // 2
    oy = (height - icon_size) // 2
    for y in range(icon_size):
        src_row = y * icon_size
        dst_row = (oy + y) * width + ox
        for x in range(icon_size):
            canvas[dst_row + x] = icon[src_row + x]
    return canvas


def assets_dir():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(root, "assets", "msix")


def widgets_dir():
    return os.path.join(os.path.dirname(assets_dir()), "widgets")


def main():
    out = assets_dir()
    os.makedirs(out, exist_ok=True)
    for name, width, height, icon_size in MSIX_ASSETS:
        pixels = center_icon(width, height, icon_size)
        write_png(os.path.join(out, name), width, height, pixels)
        print(f"wrote {name} ({width}x{height})")
    widgets = widgets_dir()
    name, width, height, icon_size = WIDGET_ICON
    write_png(os.path.join(widgets, name), width, height, center_icon(width, height, icon_size))
    print(f"wrote widgets/{name} ({width}x{height})")
    for name in WIDGET_SCREENSHOTS:
        path = os.path.join(widgets, name)
        if os.path.exists(path):
            continue  # drawn by make_widget_screenshots; keep it
        write_png(path, 300, 304, center_icon(300, 304, 96))
        print(f"wrote widgets/{name} placeholder")


if __name__ == "__main__":
    main()

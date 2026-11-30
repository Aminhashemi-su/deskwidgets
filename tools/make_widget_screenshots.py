"""Draw the Widgets picker screenshots (300 x 304, transparent rounded corners) from demo data.

The picker shows these before anyone pins a widget, and assets/widgets is readable by other
apps, so they never show real calendars or tasks. Drawn with Windows' own GDI+ through
ctypes (no Pillow), following the widget designs in deskwidgets/widgetview.py.

    .venv\\Scripts\\python.exe -m tools.make_widget_screenshots
"""

import ctypes
import os
from ctypes import wintypes

W, H = 300, 304
PAD = 16
RADIUS = 8

gdiplus = ctypes.WinDLL("gdiplus")
_P = ctypes.c_void_p
_F = ctypes.c_float


class _StartupInput(ctypes.Structure):
    _fields_ = (
        ("GdiplusVersion", ctypes.c_uint32),
        ("DebugEventCallback", ctypes.c_void_p),
        ("SuppressBackgroundThread", wintypes.BOOL),
        ("SuppressExternalCodecs", wintypes.BOOL),
    )


class _RectF(ctypes.Structure):
    _fields_ = (("X", _F), ("Y", _F), ("Width", _F), ("Height", _F))


class _Guid(ctypes.Structure):
    _fields_ = (("d1", ctypes.c_uint32), ("d2", ctypes.c_uint16), ("d3", ctypes.c_uint16), ("d4", ctypes.c_ubyte * 8))


_PNG_ENCODER = _Guid(0x557CF406, 0x1A04, 0x11D3, (ctypes.c_ubyte * 8)(0x9A, 0x73, 0x00, 0x00, 0xF8, 0x1E, 0xF3, 0x2E))


def _check(status, what):
    if status != 0:
        raise OSError(f"GDI+ {what} failed with status {status}")


def _argb(hex_colour, alpha=0xFF):
    value = int(hex_colour.lstrip("#"), 16)
    return ctypes.c_uint32((alpha << 24) | value)


class Canvas:
    """Just enough GDI+ to draw one widget card."""

    def __init__(self):
        self.bitmap = _P()
        _check(gdiplus.GdipCreateBitmapFromScan0(W, H, 0, 0x26200A, None, ctypes.byref(self.bitmap)), "bitmap")
        self.g = _P()
        _check(gdiplus.GdipGetImageGraphicsContext(self.bitmap, ctypes.byref(self.g)), "graphics")
        gdiplus.GdipSetSmoothingMode(self.g, 4)  # anti-alias
        gdiplus.GdipSetPixelOffsetMode(self.g, 4)  # high quality
        gdiplus.GdipSetTextRenderingHint(self.g, 4)  # anti-alias (ClearType needs an opaque target)
        gdiplus.GdipSetInterpolationMode(self.g, 7)  # high-quality bicubic
        gdiplus.GdipGraphicsClear(self.g, ctypes.c_uint32(0))
        self._fonts = {}

    def _brush(self, colour, alpha=0xFF):
        brush = _P()
        _check(gdiplus.GdipCreateSolidFill(_argb(colour, alpha), ctypes.byref(brush)), "brush")
        return brush

    def rounded(self, x, y, w, h, r, colour, alpha=0xFF):
        path = _P()
        gdiplus.GdipCreatePath(0, ctypes.byref(path))
        d = r * 2
        for ax, ay, start in ((x, y, 180), (x + w - d, y, 270), (x + w - d, y + h - d, 0), (x, y + h - d, 90)):
            gdiplus.GdipAddPathArc(path, _F(ax), _F(ay), _F(d), _F(d), _F(start), _F(90))
        gdiplus.GdipClosePathFigure(path)
        brush = self._brush(colour, alpha)
        gdiplus.GdipFillPath(self.g, brush, path)
        gdiplus.GdipDeleteBrush(brush)
        gdiplus.GdipDeletePath(path)

    def rect(self, x, y, w, h, colour, alpha=0xFF):
        brush = self._brush(colour, alpha)
        gdiplus.GdipFillRectangle(self.g, brush, _F(x), _F(y), _F(w), _F(h))
        gdiplus.GdipDeleteBrush(brush)

    def dot(self, cx, cy, d, colour):
        brush = self._brush(colour)
        gdiplus.GdipFillEllipse(self.g, brush, _F(cx - d / 2), _F(cy - d / 2), _F(d), _F(d))
        gdiplus.GdipDeleteBrush(brush)

    def ring(self, cx, cy, d, width, colour):
        pen = _P()
        gdiplus.GdipCreatePen1(_argb(colour), _F(width), 2, ctypes.byref(pen))
        gdiplus.GdipDrawEllipse(self.g, pen, _F(cx - d / 2), _F(cy - d / 2), _F(d), _F(d))
        gdiplus.GdipDeletePen(pen)

    def _font(self, size, semibold):
        key = (size, semibold)
        if key not in self._fonts:
            family = _P()
            name = "Segoe UI Semibold" if semibold else "Segoe UI"
            _check(gdiplus.GdipCreateFontFamilyFromName(name, None, ctypes.byref(family)), "font family")
            font = _P()
            _check(gdiplus.GdipCreateFont(family, _F(size), 0, 2, ctypes.byref(font)), "font")
            self._fonts[key] = (family, font)
        return self._fonts[key][1]

    def text(self, x, y, text, size, colour, semibold=False, width=None, align="left"):
        fmt = _P()
        gdiplus.GdipCreateStringFormat(0x1000, 0, ctypes.byref(fmt))  # no wrap
        gdiplus.GdipSetStringFormatTrimming(fmt, 3)  # ellipsis
        gdiplus.GdipSetStringFormatAlign(fmt, {"left": 0, "center": 1, "right": 2}[align])
        box = _RectF(x, y, width if width is not None else W - x - PAD, size * 1.6)
        brush = self._brush(colour)
        gdiplus.GdipDrawString(self.g, text, -1, self._font(size, semibold), ctypes.byref(box), fmt, brush)
        gdiplus.GdipDeleteBrush(brush)
        gdiplus.GdipDeleteStringFormat(fmt)

    def image(self, path, x, y, w, h):
        img = _P()
        _check(gdiplus.GdipLoadImageFromFile(path, ctypes.byref(img)), "load image")
        gdiplus.GdipDrawImageRect(self.g, img, _F(x), _F(y), _F(w), _F(h))
        gdiplus.GdipDisposeImage(img)

    def save(self, path):
        _check(gdiplus.GdipSaveImageToFile(self.bitmap, path, ctypes.byref(_PNG_ENCODER), None), "save")
        for family, font in self._fonts.values():
            gdiplus.GdipDeleteFont(font)
            gdiplus.GdipDeleteFontFamily(family)
        gdiplus.GdipDeleteGraphics(self.g)
        gdiplus.GdipDisposeImage(self.bitmap)


# Board-like colours per theme. Accent is Windows' default blue.
THEMES = {
    "Light": {
        "card": "#FFFFFF", "text": "#1B1B1B", "sub": "#616161", "accent": "#005FB8",
        "accent_fill": "#0067C0", "attention": "#C42B1C", "ring": "#8A8A8A", "tile_text": "#FFFFFF",
    },
    "Dark": {
        "card": "#2C2C2C", "text": "#FFFFFF", "sub": "#C5C5C5", "accent": "#60CDFF",
        "accent_fill": "#4CC2FF", "attention": "#FF99A4", "ring": "#9A9A9A", "tile_text": "#000000",
    },
}
GREEN, PURPLE, CORAL, BLUE = "#1D9E75", "#7F77DD", "#D85A30", "#378ADD"
TINT = 0x40  # matches widgetview._TINT_ALPHA
DOT = chr(0x00B7)
DASH = chr(0x2013)
STAR = chr(0x2605)


def _frame(c, t, title, icon):
    c.rounded(0, 0, W, H, RADIUS, t["card"])
    c.image(icon, PAD, 15, 16, 16)
    c.text(40, 13, title, 13, t["text"])
    for i in range(3):
        c.dot(W - PAD - 14 + i * 6, 23, 3, t["text"])


def agenda(c, t, icon):
    _frame(c, t, "Agenda", icon)
    c.text(PAD, 50, f"Next up {DOT} Today", 12, t["sub"], semibold=True)
    top, height = 72, 86
    c.rect(PAD, top, W - 2 * PAD, height, GREEN, TINT)
    c.rect(PAD, top, 4, height, GREEN)
    c.text(PAD + 14, top + 10, "Team standup", 18, t["text"], semibold=True)
    c.text(PAD + 14, top + 39, f"09:30{DASH}09:45", 12, t["text"])
    c.text(PAD + 14, top + 57, "Teams", 12, t["sub"])
    y = 176
    for colour, name, when in ((PURPLE, "Design review", "14:00"), (CORAL, "Alex's birthday", "Tomorrow")):
        c.dot(PAD + 4, y + 10, 8, colour)
        c.text(PAD + 16, y, name, 14, t["text"], width=180)
        c.text(PAD + 190, y + 2, when, 12, t["sub"], width=W - 2 * PAD - 190, align="right")
        y += 30
    c.text(PAD, y + 10, "3 more this week", 12, t["accent"])


def todo(c, t, icon):
    _frame(c, t, "To Do", icon)
    c.text(PAD, 50, "Tasks", 14, t["text"], semibold=True)
    c.text(PAD + 150, 52, "4 open", 12, t["sub"], width=W - 2 * PAD - 150, align="right")
    top, height = 80, 66
    c.rect(PAD, top, W - 2 * PAD, height, t["accent_fill"], TINT)
    c.ring(PAD + 23, top + height / 2, 21, 1.8, t["accent_fill"])
    c.text(PAD + 46, top + 10, "Book flights to Lisbon", 18, t["text"], semibold=True, width=W - 2 * PAD - 58)
    c.text(PAD + 46, top + 38, "Today", 12, t["attention"])
    y = 164
    for name, due in (("Renew passport", "Fri"), (f"Call the dentist {STAR}", "")):
        c.ring(PAD + 23, y + 10, 17, 1.5, t["ring"])
        c.text(PAD + 44, y, name, 14, t["text"], width=170)
        if due:
            c.text(PAD + 200, y + 2, due, 12, t["sub"], width=W - 2 * PAD - 200, align="right")
        y += 34
    c.text(PAD, y + 8, "1 more in To Do", 12, t["accent"])


def month(c, t, icon):
    _frame(c, t, "Month", icon)
    c.text(PAD, 46, "November 2026", 20, t["text"], semibold=True)
    c.text(PAD + 150, 53, "Week 47", 12, t["sub"], width=W - 2 * PAD - 150, align="right")
    col = (W - 2 * PAD) / 7
    for i, head in enumerate("MTWTFSS"):
        c.text(PAD + i * col, 82, head, 12, t["sub"], semibold=True, width=col, align="center")
    busy = {3: GREEN, 5: PURPLE, 9: BLUE, 12: GREEN, 16: PURPLE, 18: GREEN, 19: CORAL, 20: BLUE, 24: GREEN, 26: PURPLE, 27: BLUE}
    today = 18
    y = 104
    for row in range(6):
        for weekday in range(7):
            day = row * 7 + weekday - 5  # 1 November 2026 is a Sunday
            if not 1 <= day <= 30:
                continue
            x = PAD + weekday * col
            colour = t["sub"] if weekday >= 5 else t["text"]
            if day == today:
                c.rounded(x + col / 2 - 14, y - 1, 28, 20, 4, t["accent_fill"])
                colour = t["tile_text"]
            c.text(x, y, str(day), 12, colour, semibold=day == today, width=col, align="center")
            if day in busy:
                c.dot(x + col / 2, y + 23, 5, busy[day])
        y += 32


def main():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    folder = os.path.join(root, "assets", "widgets")
    icon = os.path.join(folder, "Icon.png")
    token = ctypes.c_size_t()
    start = _StartupInput(1, None, False, False)
    _check(gdiplus.GdiplusStartup(ctypes.byref(token), ctypes.byref(start), None), "startup")
    try:
        for name, draw in (("Agenda", agenda), ("Todo", todo), ("Month", month)):
            for mode, theme in THEMES.items():
                canvas = Canvas()
                draw(canvas, theme, icon)
                path = os.path.join(folder, f"{name}{mode}.png")
                canvas.save(path)
                print(f"wrote {os.path.relpath(path, root)}")
    finally:
        gdiplus.GdiplusShutdown(token)


if __name__ == "__main__":
    main()

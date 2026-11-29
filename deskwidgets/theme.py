"""Colours, fonts and sizes. Light or dark, following Windows."""

import tkinter.font as tkfont

LIGHT = {
    "CARD": "#FFFFFF",
    "TEXT": "#1D1D1F",
    "SECONDARY": "#6E6E73",
    "MUTED": "#A1A1A6",
    "FAINT": "#C7C7CC",
    "HAIRLINE": "#E5E5EA",
    "HOVER": "#F5F5F7",
    "RED": "#E24B4A",
    "BLUE": "#378ADD",
    "TOAST": "#1D1D1F",
}
DARK = {
    "CARD": "#1C1C1E",
    "TEXT": "#F5F5F7",
    "SECONDARY": "#98989D",
    "MUTED": "#6E6E73",
    "FAINT": "#48484A",
    "HAIRLINE": "#38383A",
    "HOVER": "#2C2C2E",
    "RED": "#FF453A",
    "BLUE": "#0A84FF",
    "TOAST": "#3A3A3C",
}

CARD = LIGHT["CARD"]
TEXT = LIGHT["TEXT"]
SECONDARY = LIGHT["SECONDARY"]
MUTED = LIGHT["MUTED"]
FAINT = LIGHT["FAINT"]
HAIRLINE = LIGHT["HAIRLINE"]
HOVER = LIGHT["HOVER"]
RED = LIGHT["RED"]
BLUE = LIGHT["BLUE"]
TOAST = LIGHT["TOAST"]
UNDO = "#64A9F5"
WHITE = "#FFFFFF"

_current = "light"

# Segoe Fluent Icons (private use).
CHEVRON_LEFT = "\uE76B"
CHEVRON_RIGHT = "\uE76C"
CHEVRON_DOWN = "\uE70D"
CHEVRON_UP = "\uE70E"
PIN = "\uE718"
PINNED = "\uE840"
ADD = "\uE710"
CLOSE = "\uE711"
MORE = "\uE712"
OPEN_APP = ""
CHECK = "\uE73E"
STAR = "\uE734"
STAR_FILL = "\uE735"
CALENDAR = "\uE787"
CLOCK = "\uE823"
CHECKLIST = "\uE9D5"
UPNEXT = "\uE8FD"

CARD_WIDTH = 320
MARGIN = 16
STACK_GAP = 28
GLASS_ALPHA = 0.94
UPNEXT_MIN = 200
UPNEXT_MAX = 520
MONTH_HEADER = 264
MONTH_BOTTOM = 16
MONTH_MIN = 288
MONTH_MAX = 560
PILL_WIDTH = 288
PILL_HEIGHT = 44
PILL_RADIUS = 6
TODO_HEADER = 50
TODO_PILL = 44
TODO_ROW = TODO_PILL + 6
TODO_SCROLL_HINT = 22
TODO_ADD = TODO_PILL
TODO_BOTTOM = 16
TODO_MIN_ROWS = 3
TODO_MAX_ROWS = 6
TASK_LIGHT = "#F2F2F7"

_HAND = frozenset((
    "prev", "next", "switch", "today", "openapp", "day", "signin", "retry", "pin", "menu", "event", "more",
    "row", "check", "star", "close", "add", "lists", "undo", "undo_complete", "scroll_up", "scroll_down",
))


def current():
    return _current


def apply(name):
    """Switch the module colours. Sprites are blended with CARD, so they are rebuilt after this."""
    global CARD, TEXT, SECONDARY, MUTED, FAINT, HAIRLINE, HOVER, RED, BLUE, TOAST, _current
    chosen = DARK if name == "dark" else LIGHT
    _current = "dark" if name == "dark" else "light"
    CARD = chosen["CARD"]
    TEXT = chosen["TEXT"]
    SECONDARY = chosen["SECONDARY"]
    MUTED = chosen["MUTED"]
    FAINT = chosen["FAINT"]
    HAIRLINE = chosen["HAIRLINE"]
    HOVER = chosen["HOVER"]
    RED = chosen["RED"]
    BLUE = chosen["BLUE"]
    TOAST = chosen["TOAST"]


def month_card_height(list_height):
    """Card height for a list of this logical height. Never under 288 or over 560."""
    return min(MONTH_MAX, max(MONTH_MIN, MONTH_HEADER + list_height + MONTH_BOTTOM))


def todo_rows(count):
    """Visible task rows: at least 3 slots, at most 6."""
    return min(TODO_MAX_ROWS, max(TODO_MIN_ROWS, count))


def todo_card_height(count):
    extra = TODO_SCROLL_HINT if count > TODO_MAX_ROWS else 0
    return TODO_HEADER + TODO_ROW * todo_rows(count) + extra + TODO_ADD + TODO_BOTTOM


def px(value, scale):
    """Logical pixels to physical pixels at the process DPI scale."""
    return max(1, int(round(value * scale)))


def pill_text_tops(title_linespace, scale):
    """Physical offsets of the title and line 2 inside a 44 px event pill.

    The title starts 5 px down; line 2 starts 1 px under the title's real line height.
    """
    title_top = px(5, scale)
    return title_top, title_top + title_linespace + px(1, scale)


def mix(colour, other, amount):
    """`amount` of colour and the rest of other, as '#rrggbb'."""
    def rgb(text):
        text = str(text).lstrip("#")
        return int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16)

    first = rgb(colour)
    second = rgb(other)
    parts = (int(round(second[i] + (first[i] - second[i]) * amount)) for i in range(3))
    return "#{0:02x}{1:02x}{2:02x}".format(*parts)


def task_colours(hot=False):
    """(pill, add row) backgrounds for To Do. Neutral, a step off the card."""
    base = HOVER if _current == "dark" else TASK_LIGHT
    pill = mix(TEXT, base, 0.06) if hot else base
    return pill, mix(base, CARD, 0.5)


def tag_colours(colour, base):
    """(background, text) for a small due tag on a task pill of colour `base`."""
    if _current == "dark":
        return mix(colour, base, 0.22), mix(colour, WHITE, 0.35)
    return mix(colour, base, 0.14), mix(colour, "#000000", 0.65)


def pill_colours(colour, hot=False):
    """(background, title, line 2) for an event pill in the current theme."""
    if _current == "dark":
        tint = 0.30 if hot else 0.20
        return mix(colour, CARD, tint), mix(colour, WHITE, 0.35), mix(colour, TEXT, 0.25)
    tint = 0.20 if hot else 0.12
    return mix(colour, CARD, tint), mix(colour, "#000000", 0.65), mix(colour, "#3A3A3C", 0.70)


_fit_cache = {}
_FIT_CACHE_MAX = 1024


def fit_text(font, text, width):
    """Cut a single line with an ellipsis so it stays within width.

    Results are cached per Tk font name: fonts are never reconfigured after creation, and
    redraws (every hover change) would otherwise re-measure every long title.
    """
    key = (str(font), text, width)
    hit = _fit_cache.get(key)
    if hit is not None:
        return hit
    if font.measure(text) <= width:
        fitted = text
    else:
        trimmed = text
        while trimmed and font.measure(trimmed + "\u2026") > width:
            trimmed = trimmed[:-1]
        fitted = trimmed + "\u2026"
    if len(_fit_cache) >= _FIT_CACHE_MAX:
        _fit_cache.clear()
    _fit_cache[key] = fitted
    return fitted


class Fonts:
    """Pixel sizes (negative) so type scales with the card, not with Tk's default."""

    def __init__(self, root, scale):
        names = set(tkfont.families(root))

        def family(*choices):
            for name in choices:
                if name in names:
                    return name
            return "Segoe UI"

        def make(name, size):
            return tkfont.Font(root=root, family=name, size=-px(size, scale))

        display = family("Segoe UI Variable Display", "Segoe UI")
        text = family("Segoe UI Variable Text", "Segoe UI")
        small = family("Segoe UI Variable Small", "Segoe UI")
        fluent = family("Segoe Fluent Icons", "Segoe MDL2 Assets", "Segoe UI")
        self.title = make(family("Segoe UI Variable Display Semib", "Segoe UI Semibold"), 16)
        self.year = make(display, 16)
        self.date = make(family("Segoe UI Variable Display Semib", "Segoe UI Semibold"), 40)
        self.pill = make(family("Segoe UI Variable Text Semibold", "Segoe UI Semibold"), 13)
        self.task = make(text, 14)
        self.pill_title = make(family("Segoe UI Variable Text Semibold", "Segoe UI Semibold"), 14)
        self.day = make(text, 12)
        self.today = make(family("Segoe UI Variable Text Semibold", "Segoe UI Semibold"), 12)
        self.event = make(text, 13)
        self.time = make(text, 12)
        self.strong = make(family("Segoe UI Variable Text Semibold", "Segoe UI Semibold"), 12)
        self.small = make(small, 11)
        self.label = make(family("Segoe UI Variable Small Semibol", "Segoe UI Semibold"), 11)
        self.week = make(small, 10)
        self.icon9 = make(fluent, 9)
        self.icon10 = make(fluent, 10)
        self.icon12 = make(fluent, 12)
        self.icon13 = make(fluent, 13)
        self.icon28 = make(fluent, 28)
        persian = family("Segoe UI", "Tahoma")
        self.persian = make(persian, 12)


def hand_cursor(action):
    return action in _HAND


def offline_text(moment):
    """'Offline · 13:27'. Empty when the last refresh succeeded."""
    if moment is None:
        return ""
    return "Offline \u00b7 {0:02d}:{1:02d}".format(int(moment.hour), int(moment.minute))

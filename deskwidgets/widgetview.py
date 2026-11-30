"""What the Widgets board shows: Adaptive Card templates plus the data bound into them.

Design ("next up"): each widget leads with one large, tinted item, the thing you most need
at a glance, then a short quiet list. It follows Microsoft's widget type ramp (Caption
12, Body 14, Body Large 18, Subtitle 20), a 4 px spacing rhythm, accent colour only where it
carries meaning, and Apple's advice to keep widgets glanceable rather than app-like.

Pure functions, no Windows calls. Templates are fixed text. Everything that came from a
calendar or a task list goes into the separate data JSON through json.dumps, after _clean has
made it one plain line, so a title can never change a template or become a link.

Actions carry short tokens, never Graph ids or links. A token is issued once per shown item
and never reused for another item in this process, so a tap on a card the board has not
redrawn yet can only reach the item that card showed, or nothing.
"""

import base64
import secrets
import json
import re
import struct
import zlib
from datetime import timedelta

from deskwidgets.model import (
    MONTHS,
    WEEKDAYS,
    _hm,
    event_phase,
    month_weeks,
    section_title,
    task_due_label,
    up_next_items,
)

AGENDA = "agenda"
TODO = "todo"
MONTH = "month"
KINDS = (AGENDA, TODO, MONTH)

VERBS = frozenset(("open_app", "open_event", "open_calendar", "open_todo", "complete", "refresh"))

# Rows under the hero, per size. The board draws nothing at all when a card is taller than
# the widget, so these stay within what fits.
_AGENDA_ROWS = {"medium": 2, "large": 5}
_TODO_ROWS = {"medium": 2, "large": 6}
_TITLE_LIMIT = 120
_TOKEN_LIMIT = 16
_DATA_LIMIT = 2048
_WEEKDAY_INITIALS = ("M", "T", "W", "T", "F", "S", "S")

# Written as code points so the source stays plain ASCII.
_DOT = chr(0x00B7)  # middle dot between parts of a line
_NBSP = chr(0x00A0)  # keeps an empty cell the same height
_ELLIPSIS = chr(0x2026)
_STAR = chr(0x2605)  # important task
_CAKE = chr(0x1F382)  # birthdays get a small celebration
_ZWSP = chr(0x200B)
_GREY = "#8C8C8C"  # quiet rings for the tasks below the hero


class Snapshot:
    """What the app knows right now. `events` and `tasks` are None until first loaded."""

    __slots__ = ("state", "events", "tasks", "list_name", "accent")

    def __init__(self, state, events=None, tasks=None, list_name="", accent=None):
        self.state = state  # "loading" | "signed_out" | "ready"
        self.events = events
        self.tasks = tasks
        self.list_name = list_name
        self.accent = accent  # Windows accent colour '#RRGGBB'


class Tokens:
    """Issues action tokens: one random token per item, stable while the item is shown.

    Random rather than sequential, so another program can't walk the list by guessing.
    """

    __slots__ = ("_by_item", "_used", "_limit")

    def __init__(self, limit=4096):
        self._by_item = {}
        self._used = set()
        self._limit = limit

    def issue(self, prefix, item):
        token = self._by_item.get((prefix, item))
        if token is None:
            if len(self._by_item) >= self._limit:
                self._by_item.clear()  # new tokens for everything; used ones are never reissued
            token = f"{prefix}{secrets.token_hex(6)}"
            while token in self._used:
                token = f"{prefix}{secrets.token_hex(6)}"
            self._used.add(token)
            self._by_item[(prefix, item)] = token
        return token


# ---- templates ----------------------------------------------------------------------

_CARD = {"type": "AdaptiveCard", "$schema": "http://adaptivecards.io/schemas/adaptive-card.json", "version": "1.5"}


def _card(body, **extra):
    card = dict(_CARD)
    card["body"] = body
    card.update(extra)
    return card


def _execute(verb, data=None):
    action = {"type": "Action.Execute", "verb": verb}
    if data is not None:
        action["data"] = data
    return action


def _text(text, **style):
    block = {"type": "TextBlock", "text": text, "wrap": False}
    block.update(style)
    return block


def _caption(text, **style):
    """Caption 12 on the type ramp: secondary information."""
    return _text(text, **{"size": "Small", "isSubtle": True, **style})


def _fill(url):
    """A solid background from a 1 x 1 image, stretched once. Never "Repeat": the board
    tiles a repeated image pixel by pixel, which cost it seconds of CPU per open."""
    return {"url": url, "fillMode": "Cover"}


def _spacer(width):
    return {"type": "Column", "width": width, "spacing": "None", "items": []}


def _hero(bar, title_style, lines, action, height):
    """A tinted block with a solid bar on its left edge. The board gives tinted containers no
    padding, so the block pads itself with spacer columns and a fixed height."""
    return {
        "type": "Container",
        "minHeight": height,
        "backgroundImage": _fill("${tint}"),
        "selectAction": action,
        "items": [
            {
                "type": "ColumnSet",
                "spacing": "None",
                "columns": [
                    {"type": "Column", "width": "auto", "items": [bar]},
                    _spacer("10px"),
                    {
                        "type": "Column",
                        "width": "stretch",
                        "spacing": "None",
                        "verticalContentAlignment": "Center",
                        "items": [_text("${title}", **title_style)] + lines,
                    },
                    _spacer("10px"),
                ],
            }
        ],
    }


def _event_hero(height="92px"):
    bar = {"type": "Image", "url": "${bar}", "width": "4px", "height": height, "altText": ""}
    lines = [
        _text("${when}", size="Small", color="${tone}", spacing="Small", maxLines=1),
        _caption("${place}", **{"$when": "${place != ''}", "spacing": "None", "maxLines": 1}),
    ]
    return {
        "type": "Container",
        "$data": "${hero}",
        "spacing": "Small",
        "items": [_hero(bar, {"size": "Medium", "weight": "Bolder", "wrap": True, "maxLines": 2}, lines,
                        _execute("open_event", {"t": "${t}"}), height)],
    }


# A quiet row: a dot in the calendar colour, the title, and a short time on the right.
_EVENT_ROW = {
    "type": "ColumnSet",
    "$data": "${rows}",
    "spacing": "Small",
    "selectAction": _execute("open_event", {"t": "${t}"}),
    "columns": [
        {
            "type": "Column",
            "width": "auto",
            "verticalContentAlignment": "Center",
            "items": [{"type": "Image", "url": "${dot}", "width": "8px", "height": "8px", "altText": ""}],
        },
        {"type": "Column", "width": "stretch", "spacing": "Small", "items": [_text("${title}", maxLines=1)]},
        {"type": "Column", "width": "auto", "verticalContentAlignment": "Center", "items": [_caption("${when}")]},
    ],
}

_LEAD = _caption("${lead}", **{"weight": "Bolder", "color": "${lead_tone}"})
_EMPTY = _text("${empty}", **{"$when": "${empty != ''}", "isSubtle": True, "wrap": True, "spacing": "Small"})
_MORE = _text(
    "${more}",
    **{"$when": "${more != ''}", "size": "Small", "color": "Accent", "spacing": "Medium", "selectAction": _execute("open_calendar")},
)

AGENDA_TEMPLATE = _card(
    [
        {
            # Large only: the date as a subtitle (the board's own header already says Agenda).
            "type": "ColumnSet",
            "$when": "${date != ''}",
            "selectAction": _execute("open_app"),
            "columns": [
                {"type": "Column", "width": "stretch", "items": [_text("${date}", size="Large", weight="Bolder")]},
                {"type": "Column", "width": "auto", "verticalContentAlignment": "Center", "items": [_caption("${week}")]},
            ],
        },
        {"type": "Container", "spacing": "${lead_gap}", "items": [_LEAD]},
        _event_hero(),
        _EMPTY,
        {"type": "Container", "spacing": "Medium", "items": [_EVENT_ROW]},
        _MORE,
    ]
)

AGENDA_SMALL_TEMPLATE = _card(
    [
        _LEAD,
        {
            "type": "Container",
            "$data": "${hero}",
            "spacing": "Small",
            "selectAction": _execute("open_event", {"t": "${t}"}),
            "items": [
                _text("${title}", size="Medium", weight="Bolder", wrap=True, maxLines=3),
                _text("${when}", size="Small", color="${tone}", spacing="Small", maxLines=1),
            ],
        },
        _EMPTY,
    ]
)

_TASK_HERO = {
    "type": "Container",
    "$data": "${hero}",
    "spacing": "Medium",
    "items": [
        {
            "type": "Container",
            "minHeight": "64px",
            "verticalContentAlignment": "Center",
            "backgroundImage": _fill("${tint}"),
            "items": [
                {
                    "type": "ColumnSet",
                    "spacing": "None",
                    "columns": [
                        _spacer("12px"),
                        {
                            "type": "Column",
                            "width": "auto",
                            "verticalContentAlignment": "Center",
                            "selectAction": _execute("complete", {"t": "${t}"}),
                            "items": [{"type": "Image", "url": "${ring}", "width": "22px", "height": "22px", "altText": "Complete"}],
                        },
                        {
                            "type": "Column",
                            "width": "stretch",
                            "spacing": "Medium",
                            "verticalContentAlignment": "Center",
                            "selectAction": _execute("open_todo"),
                            "items": [
                                _text("${title}", size="Medium", weight="Bolder", wrap=True, maxLines=2),
                                _text("${sub}", **{"$when": "${sub != ''}", "size": "Small", "color": "${tone}", "spacing": "None"}),
                            ],
                        },
                        _spacer("12px"),
                    ],
                }
            ],
        }
    ],
}

_TASK_ROW = {
    "type": "ColumnSet",
    "$data": "${rows}",
    "spacing": "Medium",
    "columns": [
        _spacer("14px"),
        {
            "type": "Column",
            "width": "auto",
            "verticalContentAlignment": "Center",
            "selectAction": _execute("complete", {"t": "${t}"}),
            "items": [{"type": "Image", "url": "${ring}", "width": "18px", "height": "18px", "altText": "Complete"}],
        },
        {
            "type": "Column",
            "width": "stretch",
            "spacing": "Medium",
            "verticalContentAlignment": "Center",
            "selectAction": _execute("open_todo"),
            "items": [_text("${title}", maxLines=1)],
        },
        {"type": "Column", "width": "auto", "verticalContentAlignment": "Center", "items": [_caption("${due}", color="${tone}")]},
    ],
}

TODO_TEMPLATE = _card(
    [
        {
            "type": "ColumnSet",
            "selectAction": _execute("open_todo"),
            "columns": [
                {"type": "Column", "width": "stretch", "items": [_text("${list}", weight="Bolder", maxLines=1)]},
                {"type": "Column", "width": "auto", "verticalContentAlignment": "Center", "items": [_caption("${count}")]},
            ],
        },
        _TASK_HERO,
        _TASK_ROW,
        _EMPTY,
        _text("${more}", size="Small", color="Accent", spacing="Medium", selectAction=_execute("open_todo")),
    ]
)


def _day_text(look, **style):
    return _text("${n}", **{"$when": f"${{look == '{look}'}}", "horizontalAlignment": "Center", "size": "Small", **style})


_MONTH_DAY = {
    "type": "Column",
    "$data": "${days}",
    "width": "stretch",
    "spacing": "None",
    "minHeight": "30px",  # even rows without placeholder images on free days
    "items": [
        {
            # Today sits on a small solid tile in the Windows accent colour, centred in its
            # column. The tile URL lives on the cell itself: templates resolve ${} per cell.
            "type": "ColumnSet",
            "$when": "${look == 'today'}",
            "spacing": "None",
            "columns": [
                {"type": "Column", "width": "stretch", "items": []},
                {
                    "type": "Column",
                    "width": "auto",
                    "backgroundImage": _fill("${tile}"),
                    "items": [_text("${n}", horizontalAlignment="Center", size="Small", weight="Bolder", color="Light")],
                },
                {"type": "Column", "width": "stretch", "spacing": "None", "items": []},
            ],
        },
        _day_text("day", spacing="None"),
        _day_text("weekend", isSubtle=True, spacing="None"),
        _day_text("outside", spacing="None"),
        # A dot in the colour of that day's first event. Busy days only: every image is work
        # for the board on each open, so free days carry none.
        {
            "type": "Image",
            "$when": "${dot != ''}",
            "url": "${dot}",
            "width": "6px",
            "height": "6px",
            "horizontalAlignment": "Center",
            "spacing": "Small",
            "altText": "",
        },
    ],
}

MONTH_TEMPLATE = _card(
    [
        {
            "type": "ColumnSet",
            "selectAction": _execute("open_app"),
            "columns": [
                {"type": "Column", "width": "stretch", "items": [_text("${title}", size="Large", weight="Bolder")]},
                {"type": "Column", "width": "auto", "verticalContentAlignment": "Center", "items": [_caption("${week}")]},
            ],
        },
        {
            "type": "ColumnSet",
            "spacing": "Medium",
            "columns": [
                {
                    "type": "Column",
                    "$data": "${heads}",
                    "width": "stretch",
                    "spacing": "None",
                    "items": [_caption("${n}", horizontalAlignment="Center", weight="Bolder")],
                }
            ],
        },
        {"type": "ColumnSet", "$data": "${weeks}", "spacing": "Small", "columns": [_MONTH_DAY]},
        {"type": "Container", "spacing": "Large", "items": [_LEAD]},
        _event_hero("72px"),
        _EMPTY,
    ]
)

MESSAGE_TEMPLATE = _card(
    [
        _text("${title}", size="Medium", weight="Bolder", wrap=True),
        _text("${body}", isSubtle=True, wrap=True, spacing="Small"),
    ],
    actions=[_execute("${verb}") | {"title": "${button}"}],
)

_TEMPLATES = {
    "agenda": AGENDA_TEMPLATE,
    "agenda_small": AGENDA_SMALL_TEMPLATE,
    "todo": TODO_TEMPLATE,
    "month": MONTH_TEMPLATE,
    "message": MESSAGE_TEMPLATE,
}


def _dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


_TEMPLATE_TEXT = {}


def template_text(name):
    """Each template serialized once per process."""
    text = _TEMPLATE_TEXT.get(name)
    if text is None:
        text = _dump(_TEMPLATES[name])
        _TEMPLATE_TEXT[name] = text
    return text


# ---- images -------------------------------------------------------------------------

_SWATCHES = {}
_FALLBACK = "#378ADD"
_TINT_ALPHA = 0x40  # 25%: the colour reads clearly on light and dark boards, text stays crisp


def _rgb(hex_colour):
    try:
        rgb = bytes.fromhex(hex_colour.lstrip("#")) if isinstance(hex_colour, str) and len(hex_colour) <= 9 else b""
    except ValueError:
        rgb = b""
    return rgb if len(rgb) == 3 else bytes.fromhex(_FALLBACK.lstrip("#"))


def _png(width, height, rgba_rows):
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)

    raw = b"".join(bytes([0]) + row for row in rgba_rows)
    png = (
        bytes([0x89]) + b"PNG" + bytes([13, 10, 26, 10])
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )
    return "data:image/png;base64," + base64.b64encode(png).decode("ascii")


def _cached(key, make):
    uri = _SWATCHES.get(key)
    if uri is None:
        uri = make()
        if len(_SWATCHES) < 128:
            _SWATCHES[key] = uri
    return uri


def _swatch(hex_colour, alpha):
    """A 1 x 1 PNG of one colour. Stretched it draws a bar or tints a block.
    The board colours images, not text, by hex."""
    key = ("swatch", hex_colour if isinstance(hex_colour, str) and len(hex_colour) <= 9 else "", alpha)
    return _cached(key, lambda: _png(1, 1, [_rgb(key[1]) + bytes([alpha & 0xFF])]))


def colour_bar(hex_colour):
    return _swatch(hex_colour, 0xFF)


def colour_tint(hex_colour):
    return _swatch(hex_colour, _TINT_ALPHA)


def circle(hex_colour, size, ring=0.0):
    """An anti-aliased dot (ring=0) or ring (ring = stroke width in px), drawn at twice the
    display size so it stays crisp on high-DPI screens."""
    colour = hex_colour if isinstance(hex_colour, str) and len(hex_colour) <= 9 else ""

    def make():
        rgb = _rgb(colour)
        side = size * 2
        radius = side / 2.0
        inner = max(0.0, radius - ring * 2) if ring else -1.0
        samples = 4  # 4 x 4 supersampling per pixel
        rows = []
        for y in range(side):
            row = bytearray()
            for x in range(side):
                hits = 0
                for sy in range(samples):
                    for sx in range(samples):
                        dx = x + (sx + 0.5) / samples - radius
                        dy = y + (sy + 0.5) / samples - radius
                        dist = (dx * dx + dy * dy) ** 0.5
                        if inner <= dist <= radius - 0.5:
                            hits += 1
                row += rgb + bytes([255 * hits // (samples * samples)])
            rows.append(bytes(row))
        return _png(side, side, rows)

    return _cached(("circle", colour, size, ring), make)




# ---- text ---------------------------------------------------------------------------

# Control characters (C0, DEL, C1), lone surrogates, line and paragraph separators, and
# bidirectional overrides that could make one title look like another.
_UNSAFE_RANGES = (
    (0x0000, 0x001F),
    (0x007F, 0x009F),
    (0xD800, 0xDFFF),
    (0x2028, 0x2029),
    (0x202A, 0x202E),
    (0x2066, 0x2069),
    (0x200B, 0x200F),  # zero-width and direction marks (added back below only where needed)
    (0x061C, 0x061C),
)
_UNSAFE = re.compile("[" + "".join(f"{re.escape(chr(a))}-{re.escape(chr(b))}" for a, b in _UNSAFE_RANGES) + "]")
# Markdown that TextBlock would turn into a list or a quote.
_LIST_START = re.compile(r"^(?:[-*+#>]|\d+[.)])\s")


def _clean(text, limit=_TITLE_LIMIT):
    """One line of plain text for a TextBlock: bounded, and never Markdown structure."""
    if not isinstance(text, str):
        return ""
    text = _UNSAFE.sub(" ", text[: limit * 4]).strip()
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + _ELLIPSIS
    # A zero-width space breaks "[label](url)" links, "{{DATE()}}" functions and list markers
    # without changing what the reader sees.
    text = text.replace("](", "]" + _ZWSP + "(").replace("{{", "{" + _ZWSP + "{")
    if _LIST_START.match(text):
        text = _ZWSP + text
    return text


# ---- calendar data ------------------------------------------------------------------

def _is_birthday(event):
    calendar = event.calendar_id if isinstance(event.calendar_id, str) else ""
    subject = event.subject.casefold() if isinstance(event.subject, str) else ""
    return event.all_day and ("#contacts@group.v.calendar.google.com" in calendar or "birthday" in subject)


def _title(event):
    title = _clean(event.subject) or "(No title)"
    return f"{_CAKE} {title}" if _is_birthday(event) else title


def _event_key(event, day):
    return (event.calendar_id, event.subject, event.start, event.first_day, event.link, day)


def _upcoming(events, now):
    """[(event, day)] from now through the next week, in display order, finished ones out."""
    return [(row[1], row[2]) for row in up_next_items(events or (), now.date(), now, limit=None) if row[0] == "event"]


def _lead(event, day, now):
    """(caption over the hero, tone): 'Now', 'Next up - Today', 'Next up - Thursday'."""
    today = now.date()
    if day == today and event_phase(event, now) == "now":
        return "Now", "Accent"
    return f"Next up {_DOT} {section_title(day, today)}", "Default"


def _hero_when(event, day, now):
    if day == now.date() and event_phase(event, now) == "now" and event.end is not None:
        return f"until {_hm(event.end)}", "Accent"
    return event.clock(day), "Default"


def _short_when(event, day, today):
    """Right-hand time on a quiet row, for that day: '14:00' today, 'Wed 10:30', 'Wed',
    and for a later day of a long event 'until 05:15' or 'All day'."""
    clock = event.clock(day)  # 'All day', '14:00-15:00', 'From 14:00', 'Until 05:15', '14:00'
    if clock.startswith("From "):
        clock = clock[5:]
    elif clock.startswith("Until "):
        clock = "until " + clock[6:]
    elif clock != "All day":
        clock = clock.split(chr(0x2013))[0]
    if day == today:
        return clock
    name = "Tomorrow" if day == today + timedelta(days=1) else WEEKDAYS[day.weekday()][:3]
    return name if clock == "All day" else f"{name} {clock}"


def _once(pairs):
    """Each event once, on its first upcoming day: a five-day trip is one row, not five."""
    seen = set()
    out = []
    for event, day in pairs:
        key = _event_key(event, None)
        if key not in seen:
            seen.add(key)
            out.append((event, day))
    return out


def _event_hero_data(event, day, now, tokens, issue):
    token = issue("e", _event_key(event, day))
    tokens[token] = event.link or ""
    when, tone = _hero_when(event, day, now)
    return {
        "t": token,
        "title": _title(event),
        "when": when,
        "tone": tone,
        "place": _clean(event.location),
        "bar": colour_bar(event.colour),
        "tint": colour_tint(event.colour),
    }


def _event_rows(pairs, now, tokens, issue):
    today = now.date()
    rows = []
    for event, day in pairs:
        token = issue("e", _event_key(event, day))
        tokens[token] = event.link or ""
        rows.append({"t": token, "title": _title(event), "when": _short_when(event, day, today), "dot": circle(event.colour, 8)})
    return rows


def _next_up(events, now, tokens, issue, rows_limit):
    """The lead caption, the hero and the quiet rows shared by Agenda and Month."""
    upcoming = _once(_upcoming(events, now))
    if not upcoming:
        return {"lead": "This week", "lead_tone": "Default", "hero": [], "rows": [], "more": "",
                "empty": "Nothing on your calendar for the next 7 days."}
    event, day = upcoming[0]
    lead, lead_tone = _lead(event, day, now)
    shown = upcoming[1 : 1 + rows_limit]
    rest = len(upcoming) - 1 - len(shown)
    return {
        "lead": lead,
        "lead_tone": lead_tone,
        "hero": [_event_hero_data(event, day, now, tokens, issue)],
        "rows": _event_rows(shown, now, tokens, issue),
        "more": f"{rest} more this week" if rest > 0 else "",
        "empty": "",
    }


def _agenda(size, snap, now, tokens, issue):
    today = now.date()
    if size == "small":
        data = _next_up(snap.events, now, tokens, issue, 0)
        data["empty"] = data["empty"] and "Nothing this week."
        return "agenda_small", data
    data = _next_up(snap.events, now, tokens, issue, _AGENDA_ROWS.get(size, 2))
    large = size == "large"
    data.update(
        date=f"{WEEKDAYS[today.weekday()]} {today.day} {MONTHS[today.month]}" if large else "",
        week=f"Week {today.isocalendar()[1]}" if large else "",
        lead_gap="Large" if large else "None",
    )
    return "agenda", data


def _month(snap, now, tokens, issue):
    today = now.date()
    grid = month_weeks(today.year, today.month)
    first, last = grid[0][1][0], grid[-1][1][-1]
    busy = {}  # day -> colour of its first event
    for event in sorted(snap.events or (), key=lambda e: e.sort_key()):
        day = max(event.first_day, first)
        end = min(event.last_day, last)
        while day <= end:
            busy.setdefault(day, event.colour)
            day += timedelta(days=1)
    tile = colour_bar(snap.accent or _FALLBACK)
    weeks = []
    for _week, days in grid:
        cells = []
        for day in days:
            outside = day.month != today.month
            if day == today:
                look = "today"
            elif outside:
                look = "outside"
            elif day.weekday() >= 5:
                look = "weekend"
            else:
                look = "day"
            cell = {
                "n": _NBSP if outside else str(day.day),  # only this month, like a wall calendar
                "look": look,
                "dot": circle(busy[day], 6) if day in busy and not outside else "",
            }
            if look == "today":
                cell["n"] = f"{_NBSP}{_NBSP}{day.day}{_NBSP}{_NBSP}"  # breathing room on the tile
                cell["tile"] = tile
            cells.append(cell)
        weeks.append({"days": cells})
    data = _next_up(snap.events, now, tokens, issue, 0)
    data.update(
        title=f"{MONTHS[today.month]} {today.year}",
        week=f"Week {today.isocalendar()[1]}",
        heads=[{"n": initial} for initial in _WEEKDAY_INITIALS],
        weeks=weeks,
    )
    return "month", data


# ---- tasks --------------------------------------------------------------------------

def _todo(size, snap, now, tokens, issue):
    tasks = list(snap.tasks or ())
    accent = snap.accent or _FALLBACK
    count = len(tasks)
    data = {
        "list": _clean(snap.list_name) or "Tasks",
        "count": f"{count} open" if count else "",
        "hero": [],
        "rows": [],
        "empty": "" if count else "All done. Enjoy the free time.",
        "more": "Open To Do",
    }
    if not tasks:
        return "todo", data
    first, rest = tasks[0], tasks[1 : 1 + _TODO_ROWS.get(size, 2)]
    token = issue("t", first.id)
    tokens[token] = first.id
    due, urgent = task_due_label(first, now)
    sub = due or ("Important" if first.important else "")
    data["hero"] = [
        {
            "t": token,
            "title": _clean(first.title) or "(No title)",
            "sub": _clean(sub),
            "tone": "Attention" if urgent else "Default",
            "ring": circle(accent, 22, ring=1.8),
            "tint": colour_tint(accent),
        }
    ]
    ring = circle(_GREY, 18, ring=1.5)
    for task in rest:
        token = issue("t", task.id)
        tokens[token] = task.id
        due, urgent = task_due_label(task, now)
        title = _clean(task.title) or "(No title)"
        data["rows"].append(
            {
                "t": token,
                "ring": ring,  # per row: templates resolve ${} inside each array item
                "title": f"{title} {_STAR}" if task.important else title,
                "due": _clean(due),
                "tone": "Attention" if urgent else "Default",
            }
        )
    hidden = count - 1 - len(rest)
    if hidden > 0:
        data["more"] = f"{hidden} more in To Do"
    return "todo", data


# ---- entry points -------------------------------------------------------------------

def message(title, body, button="Open Desk Lite", verb="open_app"):
    return "message", {"title": title, "body": body, "button": button, "verb": verb}


def render(kind, size, snap, now, issue):
    """(template name, data dict, {token: id or link}) for one widget."""
    tokens = {}
    if snap.state == "signed_out":
        name, data = message("Sign in to see your day", "Open Desk Lite and sign in with your Microsoft account.")
    elif kind == TODO:
        if snap.tasks is None:
            name, data = message(f"Getting your tasks{_ELLIPSIS}", "This takes a moment the first time.", "Refresh", "refresh")
        else:
            name, data = _todo(size, snap, now, tokens, issue)
    elif snap.events is None:
        name, data = message(f"Getting your calendar{_ELLIPSIS}", "This takes a moment the first time.", "Refresh", "refresh")
    elif kind == MONTH:
        name, data = _month(snap, now, tokens, issue)
    else:
        name, data = _agenda(size, snap, now, tokens, issue)
    return name, data, tokens


def payload(kind, size, snap, now, issue):
    """(template text, data text, tokens), ready for the host."""
    name, data, tokens = render(kind, size, snap, now, issue)
    return template_text(name), _dump(data), tokens


def parse_action(verb, data):
    """(verb, token) for a well-formed action from the board, else None."""
    if not isinstance(verb, str) or verb not in VERBS:
        return None
    if not isinstance(data, str) or len(data) > _DATA_LIMIT:
        return None
    token = ""
    if data:
        try:
            parsed = json.loads(data)
        except (ValueError, RecursionError):
            return None
        if not isinstance(parsed, dict):
            return None
        token = parsed.get("t", "")
        if not isinstance(token, str) or len(token) > _TOKEN_LIMIT:
            return None
    return verb, token

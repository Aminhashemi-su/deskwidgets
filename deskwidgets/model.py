"""Calendar dates and event days. No network and no Graph field names."""

from datetime import date, datetime, timedelta, timezone

MONTHS = (
    "",
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
WEEKDAYS = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)

# Fallback when Graph sends no hexColor.
PALETTE = (
    "#378ADD",
    "#1D9E75",
    "#7F77DD",
    "#BA7517",
    "#D4537E",
    "#D85A30",
)


class _FrozenValue:
    """Lightweight immutable value base with __slots__ (avoids importing dataclasses/inspect)."""

    __slots__ = ()

    def _values(self):
        return tuple(getattr(self, field) for field in self.__slots__)

    def __setattr__(self, name, value):
        raise AttributeError(f"cannot assign to field {name!r}")

    def __delattr__(self, name):
        raise AttributeError(f"cannot delete field {name!r}")

    def __eq__(self, other):
        if type(other) is not type(self):
            return NotImplemented
        return self._values() == other._values()

    def __hash__(self):
        return hash(self._values())

    def __repr__(self):
        parts = ", ".join(f"{field}={getattr(self, field)!r}" for field in self.__slots__)
        return f"{type(self).__name__}({parts})"


class CalendarInfo(_FrozenValue):
    __slots__ = ("id", "name", "colour")

    def __init__(self, id, name, colour):
        object.__setattr__(self, "id", id)
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "colour", colour)


class Event(_FrozenValue):
    __slots__ = (
        "calendar_id",
        "colour",
        "subject",
        "all_day",
        "start",
        "end",
        "first_day",
        "last_day",
        "link",
        "location",
    )

    def __init__(
        self,
        calendar_id,
        colour,
        subject,
        all_day,
        start,
        end,
        first_day,
        last_day,
        link="",
        location="",
    ):
        object.__setattr__(self, "calendar_id", calendar_id)
        object.__setattr__(self, "colour", colour)
        object.__setattr__(self, "subject", subject)
        object.__setattr__(self, "all_day", all_day)
        object.__setattr__(self, "start", start)
        object.__setattr__(self, "end", end)
        object.__setattr__(self, "first_day", first_day)
        object.__setattr__(self, "last_day", last_day)
        object.__setattr__(self, "link", link)
        object.__setattr__(self, "location", location)

    def covers(self, day):
        return self.first_day <= day <= self.last_day

    def clock(self, day):
        """Time line for this local day. A middle day of a long timed event reads as all day."""
        if self.all_day or self.start is None:
            return "All day"
        end = self.end
        if end is None or (self.start.date() == day and end.date() == day):
            if end is None:
                return _hm(self.start)
            return f"{_hm(self.start)}\u2013{_hm(end)}"
        if day == self.start.date():
            return f"From {_hm(self.start)}"
        if end.date() == day:
            return f"Until {_hm(end)}"
        return "All day"

    def sort_key(self):
        if self.all_day or self.start is None:
            return (self.first_day, 0, 0, 0)
        return (self.start.date(), 1, self.start.hour, self.start.minute)


def month_weeks(year, month):
    """Visible weeks, Monday first. Each item is (ISO week, seven dates)."""
    start, last = _grid_dates(year, month)
    weeks = []
    day = start
    while day <= last:
        days = tuple(day + timedelta(days=offset) for offset in range(7))
        weeks.append((day.isocalendar()[1], days))
        day += timedelta(days=7)
    return tuple(weeks)


def month_bounds_naive(year, month):
    """Naive local midnights: Monday of the first week, through the Monday after the last Sunday."""
    start, last = _grid_dates(year, month)
    end = last + timedelta(days=1)
    return datetime(start.year, start.month, start.day), datetime(end.year, end.month, end.day)


def up_next_bounds_naive(today):
    """Today 00:00 through the start of the day eight days later (today and seven ahead)."""
    start = datetime(today.year, today.month, today.day)
    return start, start + timedelta(days=UP_NEXT_DAYS + 1)


def month_fetch_bounds_naive(year, month, today):
    """The visible month grid. When that month contains today, also cover Up Next."""
    start, end = month_bounds_naive(year, month)
    if (today.year, today.month) == (year, month):
        _up_start, up_end = up_next_bounds_naive(today)
        if up_end > end:
            end = up_end
    return start, end


def to_utc(naive, zone=None):
    """Convert one naive local boundary. Each call takes that moment's own offset."""
    if naive.tzinfo is not None:
        raise ValueError("boundary must be naive")
    if zone is None:
        return naive.astimezone(timezone.utc)
    return naive.replace(tzinfo=zone).astimezone(timezone.utc)


def utc_stamp(naive, zone=None):
    return to_utc(naive, zone).strftime("%Y-%m-%dT%H:%M:%SZ")


def colour_for(hex_color, index):
    text = hex_color.strip() if isinstance(hex_color, str) else ""
    if text.lower() == "auto":
        text = ""
    if text.startswith("#"):
        text = text[1:]
    if len(text) == 6 and all(char in "0123456789abcdefABCDEF" for char in text):
        return "#" + text.lower()
    return PALETTE[index % len(PALETTE)]


def section_title(day, today):
    if day == today:
        return "Today"
    if day == today + timedelta(days=1):
        return "Tomorrow"
    return WEEKDAYS[day.weekday()]


# Up Next. Logical pixels. The month card is 264 + this list + 16.
LABEL_HEIGHT = 22
MORE_HEIGHT = 22
BLOCK_HEIGHT = 44
BLOCK_GAP = 6
LABEL_GAP = 4
SECTION_GAP = 10
UP_NEXT_DAYS = 7
UP_NEXT_PILLS = 5
MONTH_PILLS = 4
MORE_COLOURS = 3
LIST_LIMIT = 560 - 264 - 16


def events_on(events, day):
    """Events covering this day: all-day first, then timed events by start."""
    found = [event for event in events if event.covers(day)]
    found.sort(key=_on_day)
    return found


def event_phase(event, now):
    """'finished' once the end has passed, 'now' while a timed event is running."""
    end = _finish_at(event, now)
    if end is not None and end <= now:
        return "finished"
    if event.all_day or event.start is None:
        return "upcoming"
    start = _same_zone(event.start, now)
    if start <= now and (end is None or now < end):
        return "now"
    return "upcoming"


def line_two(event, day, now):
    """The detail line: time, then location, or 'Now' while the event is running."""
    place = event.location.strip() if isinstance(event.location, str) else ""
    if event_phase(event, now) == "now" and day == now.date():
        parts = ["Now"]
        if event.end is not None:
            parts.append("until " + _hm(event.end))
        if place:
            parts.append(place)
        return " · ".join(parts)
    text = event.clock(day)
    if place:
        return text + " · " + place
    return text


def picked_label(day):
    """Full date for a day that is not the Up Next view: 'Tuesday 24 November'."""
    return f"{WEEKDAYS[day.weekday()]} {day.day} {MONTHS[day.month]}"


def up_next_items(events, today, now, limit=UP_NEXT_PILLS, today_label=True):
    """Today's remaining events, then later days up to a week ahead.

    Finished events are left out. With nothing left today the list says so;
    `today_label=False` (the Up Next layout) then also drops the 'Today' label.
    At most `limit` pills, then one 'more' row. `limit=None` keeps every row.
    """
    todays = [event for event in events_on(events, today) if event_phase(event, now) != "finished"]
    rows = []
    if todays or today_label:
        rows.append(("label", "Today"))
    if not todays:
        rows.append(("note", "No more events today"))
    for event in todays:
        rows.append(("event", event, today))
    for offset in range(1, UP_NEXT_DAYS + 1):
        day = today + timedelta(days=offset)
        found = events_on(events, day)
        if not found:
            continue
        rows.append(("label", section_title(day, today)))
        for event in found:
            rows.append(("event", event, day))
    return rows if limit is None else take_rows(rows, limit)


def picked_items(events, day, limit=MONTH_PILLS):
    """One chosen day: its date, then its events, finished ones too. 'No events' when empty."""
    rows = [("label", picked_label(day))]
    found = events_on(events, day)
    if not found:
        rows.append(("note", "No events"))
        return rows
    for event in found:
        rows.append(("event", event, day))
    return rows if limit is None else take_rows(rows, limit)


def take_rows(rows, count):
    """Keep the first `count` events. The rest become one ('more', n, day, colours) row.

    `colours` are the distinct calendar colours of the events left out, at most three.
    """
    out = []
    seen = 0
    for row in rows:
        if row[0] == "event":
            if seen >= count:
                break
            seen += 1
        out.append(row)
    rest = [row for row in rows if row[0] == "event"][max(0, count):]
    while out and out[-1][0] == "label":
        out.pop()
    if rest:
        colours = []
        for row in rest:
            if row[1].colour not in colours:
                colours.append(row[1].colour)
        out.append(("more", len(rest), rest[0][2], tuple(colours[:MORE_COLOURS])))
    return out


def fit_rows(rows, limit, max_height, scale=1):
    """Full rows cut to at most `limit` pills and to `max_height` physical pixels."""
    total = sum(1 for row in rows if row[0] == "event")
    for count in range(min(limit, total), -1, -1):
        kept = take_rows(rows, count)
        if measure_rows(kept, scale) <= max_height:
            return kept
    return []


def slice_rows(rows, start, limit, max_height, scale=1):
    """Return (visible_rows, above, below, hidden_events) for a scrollable event list.

    Slices the event entries starting at `start`, rebuilds only the section
    labels needed for those visible events (keeping any leading empty-today
    note when `start == 0`), and fits within `limit` pills and `max_height`
    physical pixels (reserving space for the scroll footer when scrollable).
    """
    lead = []
    events = []
    current_label = None
    for row in rows:
        if row[0] == "label":
            current_label = row[1]
        elif row[0] == "note" and not events:
            if current_label is not None:
                lead.append(("label", current_label))
                current_label = None
            lead.append(row)
        elif row[0] == "event":
            events.append((current_label, row))
    total = len(events)
    if total == 0:
        return list(rows), 0, 0, ()

    start = max(0, min(start, total - 1))

    def build(count):
        window = events[start:start + count]
        out = list(lead) if start == 0 else []
        last_label = None
        for label, event_row in window:
            if label is not None and label != last_label:
                out.append(("label", label))
                last_label = label
            out.append(event_row)
        above = start
        below = total - (start + count)
        hidden = tuple(ev_row for _lbl, ev_row in events[start + count:])
        return out, above, below, hidden

    max_count = min(limit, total - start)
    for count in range(max_count, 0, -1):
        out, above, below, hidden = build(count)
        measure = list(out)
        if above > 0 or below > 0:
            measure.append(("more", below or above, None, ()))
        if measure_rows(measure, scale) <= max_height:
            return out, above, below, hidden
    return build(1)


def more_text(count, this_week):
    """'1 more event this week', '6 more events', ..."""
    noun = "event" if count == 1 else "events"
    return f"{count} more {noun} this week" if this_week else f"{count} more {noun}"


def next_wake(now, events):
    """When the list next changes: the next start or end today, or midnight.

    The result is always later than `now`, so one timer cannot spin.
    """
    soonest = _next_midnight(now)
    today = now.date()
    for event in events:
        if event.all_day or not event.covers(today):
            continue
        for moment in (event.start, event.end):
            if moment is None:
                continue
            moment = _same_zone(moment, now)
            if now < moment < soonest:
                soonest = moment
    return soonest


def measure_rows(rows, scale=1):
    """Height of these rows in physical pixels at `scale`."""
    return place_rows(rows, scale)[1]


def place_rows(rows, scale=1):
    """(row, top) pairs and the list height. Tops are physical pixels."""
    placed = []
    top = 0
    previous = None
    for row in rows:
        kind = row[0]
        top += _row_gap(previous, kind, scale)
        placed.append((row, top))
        top += _row_height(kind, scale)
        previous = kind
    return placed, top


# Persian (Solar Hijri) date, computed locally. Month names and digits in Persian.
JALALI_MONTHS = (
    "",
    "فروردین",
    "اردیبهشت",
    "خرداد",
    "تیر",
    "مرداد",
    "شهریور",
    "مهر",
    "آبان",
    "آذر",
    "دی",
    "بهمن",
    "اسفند",
)
_PERSIAN_DIGITS = str.maketrans(
    "0123456789", "۰۱۲۳۴۵۶۷۸۹"
)
_DAYS_BEFORE = (0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334)


def to_jalali(day):
    """(year, month, day) in the Solar Hijri calendar, by the 33-year cycle arithmetic."""
    gy, gm, gd = day.year, day.month, day.day
    gy2 = gy + 1 if gm > 2 else gy
    days = (
        355666 + 365 * gy + (gy2 + 3) // 4 - (gy2 + 99) // 100 + (gy2 + 399) // 400
        + gd + _DAYS_BEFORE[gm - 1]
    )
    jy = -1595 + 33 * (days // 12053)
    days %= 12053
    jy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        jy += (days - 1) // 365
        days = (days - 1) % 365
    if days < 186:
        return jy, 1 + days // 31, 1 + days % 31
    return jy, 7 + (days - 186) // 30, 1 + (days - 186) % 30


def persian_digits(number):
    return str(number).translate(_PERSIAN_DIGITS)


def persian_parts(day):
    """Day, month name and year, each in Persian: ('۲', 'آذر', '۱۴۰۵')."""
    jy, jm, jd = to_jalali(day)
    return persian_digits(jd), JALALI_MONTHS[jm], persian_digits(jy)


def persian_date(day):
    """'۲ آذر ۱۴۰۵' in reading order (right to left)."""
    return " ".join(persian_parts(day))


def _on_day(event):
    if event.all_day or event.start is None:
        return (0, event.first_day.toordinal(), 0, 0, 0)
    start = event.start
    return (1, start.year, start.month, start.day, start.hour, start.minute)


def _finish_at(event, now):
    """When the event is over. An all-day event ends at the next local midnight."""
    if event.all_day:
        day = event.last_day + timedelta(days=1)
        return datetime(day.year, day.month, day.day, tzinfo=now.tzinfo)
    if event.end is None:
        return None
    return _same_zone(event.end, now)


def _same_zone(moment, now):
    if moment.tzinfo is None and now.tzinfo is not None:
        return moment.replace(tzinfo=now.tzinfo)
    return moment


def _next_midnight(now):
    day = now.date() + timedelta(days=1)
    return datetime(day.year, day.month, day.day, tzinfo=now.tzinfo)


def _row_gap(previous, kind, scale):
    if previous is None:
        return 0
    if previous == "label":
        return _px(LABEL_GAP, scale) if kind == "event" else 0
    if previous in ("event", "more", "scroll"):
        return _px(SECTION_GAP if kind == "label" else BLOCK_GAP, scale)
    if previous == "note" and kind == "label":
        return _px(BLOCK_GAP, scale)
    return 0


def _row_height(kind, scale):
    if kind in ("label", "note"):
        return _px(LABEL_HEIGHT, scale)
    if kind in ("more", "scroll"):
        return _px(MORE_HEIGHT, scale)
    return _px(BLOCK_HEIGHT, scale)


def _px(value, scale):
    return max(1, int(round(value * scale)))


def _hm(moment):
    return f"{moment.hour:02d}:{moment.minute:02d}"


_MONTHS_SHORT = (
    "",
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)


class TaskList(_FrozenValue):
    __slots__ = ("id", "name", "default")

    def __init__(self, id, name, default):
        object.__setattr__(self, "id", id)
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "default", default)


def order_lists(lists):
    """The well-known Tasks list first, then the rest A to Z."""
    return tuple(sorted(lists, key=lambda item: (not item.default, item.name.casefold())))


class Task(_FrozenValue):
    __slots__ = ("id", "title", "due", "important", "remind_at")

    def __init__(self, id, title, due, important=False, remind_at=None):
        object.__setattr__(self, "id", id)
        object.__setattr__(self, "title", title)
        object.__setattr__(self, "due", due)
        object.__setattr__(self, "important", important)
        object.__setattr__(self, "remind_at", remind_at)

    @property
    def target_date(self):
        if self.due is not None:
            return self.due
        if self.remind_at is not None:
            return self.remind_at.date()
        return None

    @property
    def timed(self):
        return self.target_date is not None


def order_tasks(tasks):
    """Time-sensitive tasks first (soonest first), then regular tasks in original order."""
    indexed = list(enumerate(tasks))

    def key(pair):
        index, task = pair
        day = task.target_date
        if day is None:
            return (1, 0, 0, 0, index)
        if task.remind_at is not None:
            return (0, day.toordinal(), task.remind_at.hour, task.remind_at.minute, index)
        return (0, day.toordinal(), 24, 0, index)

    indexed.sort(key=key)
    return [task for _index, task in indexed]


def apply_task_order(tasks, saved_ids):
    """Apply a user-saved task-ID order while placing newly arrived tasks at the top.

    Unknown/stale IDs in `saved_ids` are ignored. Empty `saved_ids` keeps `tasks` as-is.
    """
    items = list(tasks)
    if not saved_ids or len(items) < 2:
        return items
    rank = {task_id: idx for idx, task_id in enumerate(saved_ids)}
    fresh = [task for task in items if task.id not in rank]
    ordered = [task for task in items if task.id in rank]
    ordered.sort(key=lambda task: rank[task.id])
    return fresh + ordered


def due_label(due, today):
    """(text, urgent). Urgent is today or overdue, drawn in red."""
    if due is None:
        return "", False
    if due == today:
        return "Today", True
    if due < today:
        return _day_month(due), True
    if due == today + timedelta(days=1):
        return "Tomorrow", False
    if due <= today + timedelta(days=6):
        return WEEKDAYS[due.weekday()][:3], False
    return _day_month(due), False


def task_due_label(task, now):
    """(text, urgent) for a task, including 24-hour reminder/due time when present."""
    today = now.date()
    target = task.target_date
    if target is None:
        return "", False
    text, urgent = due_label(target, today)
    remind = task.remind_at
    if remind is not None:
        hm = _hm(remind)
        if remind.date() == target:
            text = f"{text} \u00b7 {hm}"
        else:
            rem_day, _ = due_label(remind.date(), today)
            text = f"{text} \u00b7 {rem_day} {hm}"
        if _same_zone(remind, now) <= now:
            urgent = True
    return text, urgent


def _day_month(day):
    return f"{day.day} {_MONTHS_SHORT[day.month]}"


def _grid_dates(year, month):
    first = date(year, month, 1)
    start = first - timedelta(days=first.weekday())
    if month == 12:
        following = date(year + 1, 1, 1)
    else:
        following = date(year, month + 1, 1)
    last_of_month = following - timedelta(days=1)
    last = last_of_month + timedelta(days=(6 - last_of_month.weekday()) % 7)
    return start, last

"""Widgets board rendering: valid cards, plain-text data, and safe action tokens. No network."""

import json
import unittest
from datetime import date, datetime, timedelta

from deskwidgets import widgetview as wv
from deskwidgets.model import Event, Task

NOW = datetime(2026, 11, 30, 9, 15).astimezone()
TODAY = NOW.date()


def _event(subject, start_hour=10, days=0, minutes=60, location="Teams", all_day=False, colour="#D4537E"):
    day = TODAY + timedelta(days=days)
    if all_day:
        return Event("c1", colour, subject, True, None, None, day, day)
    start = NOW.replace(hour=start_hour, minute=0) + timedelta(days=days)
    return Event("c1", colour, subject, False, start, start + timedelta(minutes=minutes), day, day,
                 link="https://outlook.live.com/calendar/item/1", location=location)


EVENTS = (
    _event("Design review", 9, minutes=120),
    _event("Late call", 20, location=""),
    _event("Standup", 9, days=1),
    _event("Holiday", days=2, all_day=True),
)
TASKS = tuple(Task(f"id{i}", f"Task {i}", TODAY - timedelta(days=1) if i == 0 else None, i == 1) for i in range(12))
SIZES = (("agenda", "small"), ("agenda", "medium"), ("agenda", "large"), ("todo", "medium"), ("todo", "large"), ("month", "large"))


def _shown(data):
    card = json.loads(data)
    return card.get("hero", []) + card.get("rows", [])


def _payload(kind, size, snap, issuer=None):
    issuer = issuer or wv.Tokens()
    return wv.payload(kind, size, snap, NOW, issuer.issue)


class RenderTests(unittest.TestCase):
    def test_every_kind_size_and_state_is_valid_json(self):
        snaps = (
            wv.Snapshot("loading"),
            wv.Snapshot("signed_out"),
            wv.Snapshot("ready", (), (), ""),
            wv.Snapshot("ready", EVENTS, TASKS, "Tasks"),
        )
        for kind, size in SIZES:
            for snap in snaps:
                template, data, tokens = _payload(kind, size, snap)
                self.assertIn(template, {wv.template_text(n) for n in wv._TEMPLATES})
                json.loads(template)
                json.loads(data)
                self.assertIsInstance(tokens, dict)

    def test_tokens_map_only_shown_items(self):
        _t, data, tokens = _payload("todo", "medium", wv.Snapshot("ready", EVENTS, TASKS, "Tasks"))
        shown = _shown(data)
        self.assertEqual(len(shown), 3)  # the hero task plus two rows
        self.assertEqual(set(tokens), {row["t"] for row in shown})
        self.assertEqual(json.loads(data)["more"], "9 more in To Do")
        _t, data, tokens = _payload("agenda", "medium", wv.Snapshot("ready", EVENTS, TASKS, "Tasks"))
        self.assertEqual(set(tokens), {row["t"] for row in _shown(data)})

    def test_tokens_are_stable_per_item_and_never_reused(self):
        issuer = wv.Tokens()
        snap = wv.Snapshot("ready", EVENTS, TASKS[:3], "Tasks")
        _t, first, tokens_a = _payload("todo", "medium", snap, issuer)
        _t, again, _tokens = _payload("todo", "medium", snap, issuer)
        self.assertEqual(first, again)  # same content renders identically (no needless pushes)
        _t, _d, tokens_b = _payload("todo", "medium", wv.Snapshot("ready", EVENTS, TASKS[1:3], "Tasks"), issuer)
        # The token that meant task 0 is gone, and no other task took it over.
        gone = [t for t, tid in tokens_a.items() if tid == "id0"][0]
        self.assertNotIn(gone, tokens_b)
        for token, task_id in tokens_b.items():
            self.assertEqual(tokens_a[token], task_id)

    def test_tokens_are_random_and_fit_the_limit(self):
        issuer = wv.Tokens()
        tokens = {issuer.issue("t", f"id{i}") for i in range(200)}
        self.assertEqual(len(tokens), 200)
        self.assertTrue(all(len(t) <= wv._TOKEN_LIMIT and t.startswith("t") for t in tokens))
        self.assertNotIn("t1", tokens)

    def test_backgrounds_are_stretched_never_tiled(self):
        # A repeated 1 x 1 image made the Widgets board spend seconds of CPU on every open.
        for name in wv._TEMPLATES:
            self.assertNotIn('"Repeat"', wv.template_text(name), name)

    def test_template_never_carries_data(self):
        hostile = Task("x", '"${list}" [Join](https://evil.example) {{DATE(2026-01-01)}}', None)
        template, data, _tokens = _payload("todo", "medium", wv.Snapshot("ready", (), (hostile,), "L"))
        self.assertNotIn("evil", template)
        title = _shown(data)[0]["title"]
        self.assertNotIn("](", title)
        self.assertNotIn("{{", title)

    def test_month_marks_today_weekends_and_other_months(self):
        _t, data, _tokens = _payload("month", "large", wv.Snapshot("ready", EVENTS, (), ""))
        cells = [cell for week in json.loads(data)["weeks"] for cell in week["days"]]
        looks = {cell["look"] for cell in cells}
        self.assertEqual(looks, {"today", "day", "weekend", "outside"})
        today = [cell for cell in cells if cell["look"] == "today"]
        self.assertEqual(len(today), 1)
        self.assertEqual(today[0]["n"].strip(wv._NBSP), str(TODAY.day))
        # The tile must sit on the cell: Adaptive Card templates resolve ${} per array item.
        self.assertTrue(today[0]["tile"].startswith("data:image/png;base64,"))
        self.assertTrue(all(cell["n"] == wv._NBSP for cell in cells if cell["look"] == "outside"))

    def test_next_up_hero_is_tinted_and_rows_carry_colour_dots(self):
        _t, data, _tokens = _payload("agenda", "large", wv.Snapshot("ready", EVENTS, (), ""))
        card = json.loads(data)
        hero = card["hero"][0]
        self.assertEqual(hero["title"], "Design review")  # running now, so it leads
        self.assertEqual(card["lead"], "Now")
        self.assertEqual(hero["tint"], wv.colour_tint("#D4537E"))
        self.assertTrue(all(row["dot"] == wv.circle("#D4537E", 8) for row in card["rows"]))
        self.assertTrue(card["date"])

    def test_birthdays_get_a_cake_and_empty_week_has_a_friendly_note(self):
        birthday = _event("Sam's birthday", days=1, all_day=True)
        _t, data, _tokens = _payload("agenda", "medium", wv.Snapshot("ready", (birthday,), (), ""))
        self.assertTrue(json.loads(data)["hero"][0]["title"].startswith(wv._CAKE))
        _t, data, _tokens = _payload("agenda", "medium", wv.Snapshot("ready", (), (), ""))
        card = json.loads(data)
        self.assertEqual(card["hero"], [])
        self.assertTrue(card["empty"])

    def test_long_event_does_not_starve_later_dots(self):
        long_one = Event("c", "#378ADD", "Trip", True, None, None, date(2026, 1, 1), date(2026, 12, 31))
        late = _event("Late", 10, days=-1)
        _t, data, _tokens = _payload("month", "large", wv.Snapshot("ready", (long_one, late), (), ""))
        dots = [cell["dot"] for week in json.loads(data)["weeks"] for cell in week["days"] if cell["look"] != "outside"]
        self.assertTrue(all(dot for dot in dots))


class RowTimeTests(unittest.TestCase):
    def test_rows_show_the_time_for_their_own_day_and_events_appear_once(self):
        late = NOW.replace(hour=23, minute=59)
        start = late.replace(hour=23, minute=30)
        overnight = Event("c", "#378ADD", "Overnight", False, start, start + timedelta(hours=1),
                          start.date(), start.date() + timedelta(days=1))
        trip_start = NOW.replace(hour=8, minute=0) + timedelta(days=1)
        trip = Event("c", "#378ADD", "Trip", False, trip_start, trip_start + timedelta(days=3),
                     trip_start.date(), trip_start.date() + timedelta(days=3))
        snap = wv.Snapshot("ready", (overnight, trip), (), "")
        _t, data, _tokens = wv.payload("agenda", "large", snap, late, wv.Tokens().issue)
        card = json.loads(data)
        titles = [card["hero"][0]["title"]] + [row["title"] for row in card["rows"]]
        self.assertEqual(titles, ["Overnight", "Trip"])  # each once, the hero not repeated
        self.assertNotIn("23:30", card["rows"][0]["when"])
        self.assertEqual(wv._short_when(trip, trip.last_day, trip.first_day), _short_day(trip.last_day) + " until 08:00")
        self.assertEqual(wv._short_when(trip, trip.first_day + timedelta(days=1), trip.first_day), "Tomorrow")

    def test_month_dots_stay_inside_the_month(self):
        cross = Event("c", "#378ADD", "Cross", True, None, None, date(2026, 11, 28), date(2026, 12, 3))
        _t, data, _tokens = _payload("month", "large", wv.Snapshot("ready", (cross,), (), ""))
        cells = [cell for week in json.loads(data)["weeks"] for cell in week["days"]]
        self.assertTrue(all(cell["dot"] == "" for cell in cells if cell["look"] == "outside"))


def _short_day(day):
    return ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")[day.weekday()]


class CleanTests(unittest.TestCase):
    def test_bounds_controls_and_markdown(self):
        self.assertEqual(len(wv._clean("x" * 10000)), wv._TITLE_LIMIT)
        self.assertEqual(wv._clean("a\nb\tc\x7fd"), "a b c d")
        self.assertTrue(wv._clean("- item").startswith(wv._ZWSP))
        self.assertTrue(wv._clean("2. step").startswith(wv._ZWSP))
        self.assertEqual(wv._clean(None), "")

    def test_lone_surrogates_and_bidi_are_removed(self):
        text = wv._clean("a" + chr(0xD83D) + "b" + chr(0x202E) + "c" + chr(0x2028))
        text.encode("utf-16-le")  # must not raise
        self.assertNotIn(chr(0x202E), text)

    def test_colour_bar_handles_bad_input(self):
        for bad in (None, 5, "nothex", "#12", "#" + "f" * 5000):
            self.assertTrue(wv.colour_bar(bad).startswith("data:image/png;base64,"))


class ParseActionTests(unittest.TestCase):
    def test_accepts_well_formed(self):
        self.assertEqual(wv.parse_action("complete", '{"t":"t1f"}'), ("complete", "t1f"))
        self.assertEqual(wv.parse_action("open_app", ""), ("open_app", ""))

    def test_rejects_everything_else(self):
        for verb, data in (
            ("delete", "{}"),
            (None, "{}"),
            ("complete", "[1]"),
            ("complete", '"t0"'),
            ("complete", "{bad"),
            ("complete", '{"t":5}'),
            ("complete", '{"t":"' + "x" * 40 + '"}'),
            ("complete", "[" * 100000),
            ("complete", None),
        ):
            self.assertIsNone(wv.parse_action(verb, data), (verb, str(data)[:20]))


if __name__ == "__main__":
    unittest.main()

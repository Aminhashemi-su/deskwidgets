"""Month grid, ISO weeks, and DST-safe boundaries. No network."""

import unittest
from datetime import date, datetime, timedelta, timezone, tzinfo

from deskwidgets.model import (
    LIST_LIMIT,
    PALETTE,
    Event,
    event_phase,
    fit_rows,
    line_two,
    measure_rows,
    month_bounds_naive,
    month_fetch_bounds_naive,
    month_weeks,
    next_wake,
    more_text,
    persian_date,
    picked_items,
    slice_rows,
    to_jalali,
    to_utc,
    up_next_bounds_naive,
    up_next_items,
)


class _SummerWinter(tzinfo):
    """UTC+1 through March, UTC+2 from April. Enough to check a clock change."""

    def utcoffset(self, dt):
        return timedelta(hours=2 if dt is not None and dt.month >= 4 else 1)

    def dst(self, dt):
        return timedelta(hours=1 if dt is not None and dt.month >= 4 else 0)

    def tzname(self, dt):
        return "CEST" if dt is not None and dt.month >= 4 else "CET"


class MonthGridTests(unittest.TestCase):
    def test_november_2026_starts_monday_and_uses_iso_weeks(self):
        weeks = month_weeks(2026, 11)
        self.assertEqual(len(weeks), 6)
        self.assertEqual(weeks[0][0], 44)
        self.assertEqual(weeks[0][1][0], date(2026, 10, 26))
        self.assertEqual(weeks[0][1][6], date(2026, 11, 1))
        self.assertEqual(weeks[-1][0], 49)
        self.assertEqual(weeks[-1][1][0], date(2026, 11, 30))
        self.assertEqual(weeks[-1][1][-1], date(2026, 12, 6))
        for _number, days in weeks:
            self.assertEqual(len(days), 7)
            self.assertEqual(days[0].weekday(), 0)
            self.assertEqual(days[-1].weekday(), 6)

    def test_bounds_are_naive_local_midnights(self):
        start, end = month_bounds_naive(2026, 3)
        self.assertIsNone(start.tzinfo)
        self.assertIsNone(end.tzinfo)
        self.assertEqual(start, datetime(2026, 2, 23))
        self.assertEqual(end, datetime(2026, 4, 6))

    def test_each_boundary_uses_its_own_offset(self):
        start, end = month_bounds_naive(2026, 3)
        start_utc = to_utc(start, _SummerWinter())
        end_utc = to_utc(end, _SummerWinter())
        self.assertEqual(start_utc, datetime(2026, 2, 22, 23, tzinfo=timezone.utc))
        self.assertEqual(end_utc, datetime(2026, 4, 5, 22, tzinfo=timezone.utc))
        self.assertNotEqual(start_utc.hour, end_utc.hour)

    def test_default_conversion_calls_astimezone_per_boundary(self):
        start, end = month_bounds_naive(2026, 3)
        self.assertEqual(to_utc(start), start.astimezone(timezone.utc))
        self.assertEqual(to_utc(end), end.astimezone(timezone.utc))
        local_gap = end - start
        utc_gap = to_utc(end) - to_utc(start)
        offset_delta = start.astimezone().utcoffset() - end.astimezone().utcoffset()
        self.assertEqual(utc_gap, local_gap + offset_delta)
        self.assertNotEqual(offset_delta, timedelta(0))

    def test_up_next_is_today_and_seven_more_local_days(self):
        start, end = up_next_bounds_naive(date(2026, 11, 23))
        self.assertEqual(start, datetime(2026, 11, 23))
        self.assertEqual(end, datetime(2026, 12, 1))
        self.assertIsNone(start.tzinfo)


class PaletteTests(unittest.TestCase):
    def test_fallback_colours_follow_the_design(self):
        self.assertEqual(
            PALETTE,
            ("#378ADD", "#1D9E75", "#7F77DD", "#BA7517", "#D4537E", "#D85A30"),
        )


class ClockTests(unittest.TestCase):
    def test_same_day_is_a_range_and_midnight_uses_from_and_until(self):
        same = _event(
            datetime(2026, 11, 24, 10, 0, tzinfo=timezone.utc),
            datetime(2026, 11, 24, 11, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(same.clock(date(2026, 11, 24)), "10:00\u201311:00")
        crossing = _event(
            datetime(2026, 11, 24, 22, 0, tzinfo=timezone.utc),
            datetime(2026, 11, 25, 14, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(crossing.clock(date(2026, 11, 24)), "From 22:00")
        self.assertEqual(crossing.clock(date(2026, 11, 25)), "Until 14:00")


class JalaliTests(unittest.TestCase):
    def test_known_dates(self):
        self.assertEqual(to_jalali(date(2026, 3, 21)), (1405, 1, 1))
        self.assertEqual(to_jalali(date(2026, 3, 20)), (1404, 12, 29))
        self.assertEqual(to_jalali(date(2026, 11, 23)), (1405, 9, 2))
        self.assertEqual(to_jalali(date(2026, 12, 31)), (1405, 10, 10))

    def test_a_leap_year_ends_on_30_esfand(self):
        self.assertEqual(to_jalali(date(2025, 3, 20)), (1403, 12, 30))
        self.assertEqual(to_jalali(date(2025, 3, 21)), (1404, 1, 1))
        self.assertEqual(to_jalali(date(2024, 2, 29)), (1402, 12, 10))

    def test_persian_digits_and_month_name(self):
        self.assertEqual(persian_date(date(2026, 11, 23)), "۲ آذر ۱۴۰۵")


class PhaseTests(unittest.TestCase):
    def test_a_timed_event_is_finished_now_or_still_ahead(self):
        now = datetime(2026, 11, 23, 15, 0, tzinfo=timezone.utc)
        done = _timed(date(2026, 11, 23), 9, 0, 10, 0, "Standup")
        running = _timed(date(2026, 11, 23), 14, 0, 17, 0, "Lecture")
        later = _timed(date(2026, 11, 23), 18, 0, 19, 0, "Dinner")
        self.assertEqual(event_phase(done, now), "finished")
        self.assertEqual(event_phase(running, now), "now")
        self.assertEqual(event_phase(later, now), "upcoming")
        self.assertEqual(event_phase(running, running.start), "now")
        self.assertEqual(event_phase(running, running.end), "finished")

    def test_an_all_day_event_is_not_now_and_ends_at_the_next_midnight(self):
        now = datetime(2026, 11, 23, 15, 0, tzinfo=timezone.utc)
        today = _all_day(date(2026, 11, 23), date(2026, 11, 23), "Holiday")
        yesterday = _all_day(date(2026, 11, 22), date(2026, 11, 22), "Away")
        self.assertEqual(event_phase(today, now), "upcoming")
        self.assertEqual(event_phase(yesterday, now), "finished")
        self.assertEqual(
            event_phase(today, datetime(2026, 11, 24, tzinfo=timezone.utc)),
            "finished",
        )


class LineTwoTests(unittest.TestCase):
    def test_time_then_place_and_now_while_it_runs(self):
        day = date(2026, 11, 23)
        event = _timed(day, 15, 0, 17, 0, "Talk", "Main Hall")
        before = datetime(2026, 11, 23, 12, 0, tzinfo=timezone.utc)
        during = datetime(2026, 11, 23, 16, 0, tzinfo=timezone.utc)
        self.assertEqual(line_two(event, day, before), "15:00\u201317:00 \u00b7 Main Hall")
        self.assertEqual(line_two(event, day, during), "Now \u00b7 until 17:00 \u00b7 Main Hall")
        self.assertEqual(line_two(_all_day(day, day, "Holiday"), day, during), "All day")
        placed = Event(
            "cal", "#1D9E75", "Holiday", True, None, None, day, day, "", "Aula"
        )
        self.assertEqual(line_two(placed, day, during), "All day \u00b7 Aula")

    def test_a_midnight_crossing_keeps_from_until_and_the_place(self):
        start_day = date(2026, 11, 24)
        end_day = date(2026, 11, 25)
        event = _timed(start_day, 22, 0, 14, 0, "Late", "Hall", end_day)
        before = datetime(2026, 11, 24, 20, 0, tzinfo=timezone.utc)
        during = datetime(2026, 11, 24, 23, 0, tzinfo=timezone.utc)
        next_morning = datetime(2026, 11, 25, 10, 0, tzinfo=timezone.utc)
        self.assertEqual(line_two(event, start_day, before), "From 22:00 \u00b7 Hall")
        self.assertEqual(line_two(event, start_day, during), "Now \u00b7 until 14:00 \u00b7 Hall")
        self.assertEqual(line_two(event, end_day, during), "Until 14:00 \u00b7 Hall")
        self.assertEqual(line_two(event, end_day, next_morning), "Now \u00b7 until 14:00 \u00b7 Hall")


class UpNextTests(unittest.TestCase):
    def test_order_is_all_day_then_timed_and_empty_days_are_skipped(self):
        today = date(2026, 11, 23)
        now = datetime(2026, 11, 23, 15, 0, tzinfo=timezone.utc)
        events = [
            _timed(today, 9, 0, 10, 0, "Standup"),
            _all_day(today, today, "Holiday"),
            _timed(date(2026, 11, 22), 22, 0, 12, 0, "Overnight", end_day=today),
            _timed(today, 14, 0, 17, 0, "Lecture"),
            _timed(date(2026, 11, 24), 11, 0, 12, 0, "Sync"),
            _all_day(date(2026, 11, 26), date(2026, 11, 26), "Trip"),
        ]
        rows = up_next_items(events, today, now)
        self.assertEqual(
            [_label(row) for row in rows],
            [
                "Today",
                "Holiday",
                "Lecture",
                "Tomorrow",
                "Sync",
                "Thursday",
                "Trip",
            ],
        )
        self.assertNotIn("Wednesday", [_label(row) for row in rows])

    def test_finished_events_are_hidden_and_an_empty_today_says_so(self):
        today = date(2026, 11, 23)
        now = datetime(2026, 11, 23, 15, 0, tzinfo=timezone.utc)
        events = [
            _timed(today, 9, 0, 10, 0, "Standup"),
            _timed(today, 11, 0, 12, 0, "Review"),
            _timed(date(2026, 11, 24), 11, 0, 12, 0, "Sync"),
        ]
        rows = up_next_items(events, today, now)
        self.assertEqual(
            [_label(row) for row in rows],
            ["Today", "No more events today", "Tomorrow", "Sync"],
        )
        upnext = up_next_items(events, today, now, today_label=False)
        self.assertEqual(
            [_label(row) for row in upnext],
            ["No more events today", "Tomorrow", "Sync"],
        )

    def test_up_next_shows_five_pills_then_more_with_their_colours(self):
        today = date(2026, 11, 23)
        now = datetime(2026, 11, 23, 8, 0, tzinfo=timezone.utc)
        events = [_timed(today, 9, 0, 9, 30, f"T{index}") for index in range(6)]
        events.append(_coloured(_timed(date(2026, 11, 24), 11, 0, 12, 0, "Sync"), "#d4537e"))
        events.append(_coloured(_timed(date(2026, 11, 25), 11, 0, 12, 0, "Plan"), "#1d9e75"))
        events.append(_coloured(_timed(date(2026, 11, 25), 13, 0, 14, 0, "Gym"), "#7f77dd"))
        events.append(_coloured(_timed(date(2026, 11, 26), 13, 0, 14, 0, "Run"), "#ba7517"))
        rows = up_next_items(events, today, now, today_label=False)
        kinds = [row[0] for row in rows]
        self.assertEqual(kinds.count("event"), 5)
        self.assertEqual(rows[-1], ("more", 5, today, ("#378ADD", "#d4537e", "#1d9e75")))
        self.assertNotIn("Tomorrow", [_label(row) for row in rows])

    def test_the_month_list_keeps_four_pills(self):
        today = date(2026, 11, 23)
        now = datetime(2026, 11, 23, 8, 0, tzinfo=timezone.utc)
        events = [_timed(today, 9 + index, 0, 9 + index, 30, f"T{index}") for index in range(4)]
        events.append(_timed(date(2026, 11, 24), 11, 0, 12, 0, "Sync"))
        rows = fit_rows(up_next_items(events, today, now, limit=None), 4, LIST_LIMIT)
        self.assertEqual([_label(row) for row in rows], ["Today", "T0", "T1", "T2", "T3", "+1"])
        self.assertEqual(rows[-1][3], ("#378ADD",))

    def test_a_picked_day_keeps_finished_events_and_four_pills(self):
        day = date(2026, 11, 24)
        events = [_all_day(day, day, "Holiday")]
        events.extend(_timed(day, 9 + index, 0, 9 + index, 30, f"T{index}") for index in range(5))
        rows = picked_items(events, day)
        self.assertEqual(rows[0], ("label", "Tuesday 24 November"))
        self.assertEqual(rows[1][1].subject, "Holiday")
        self.assertEqual(sum(1 for row in rows if row[0] == "event"), 4)
        self.assertEqual(rows[-1][:2], ("more", 2))
        self.assertEqual(rows[-1][3], ("#378ADD",))
        empty = picked_items([], date(2026, 11, 25))
        self.assertEqual(empty, [("label", "Wednesday 25 November"), ("note", "No events")])

    def test_the_more_line_counts_events(self):
        self.assertEqual(more_text(1, True), "1 more event this week")
        self.assertEqual(more_text(6, True), "6 more events this week")
        self.assertEqual(more_text(2, False), "2 more events")

    def test_the_list_stops_seven_days_ahead(self):
        today = date(2026, 11, 23)
        now = datetime(2026, 11, 23, 8, 0, tzinfo=timezone.utc)
        last = today + timedelta(days=7)
        beyond = today + timedelta(days=8)
        events = [
            _timed(last, 10, 0, 11, 0, "Edge"),
            _timed(beyond, 10, 0, 11, 0, "Too far"),
        ]
        labels = [_label(row) for row in up_next_items(events, today, now)]
        self.assertIn("No more events today", labels)
        self.assertIn("Edge", labels)
        self.assertNotIn("Too far", labels)

    def test_many_day_headers_still_fit_under_the_card(self):
        today = date(2026, 11, 23)
        now = datetime(2026, 11, 23, 8, 0, tzinfo=timezone.utc)
        events = [
            _timed(today + timedelta(days=offset), 10, 0, 11, 0, f"Day{offset}")
            for offset in range(6)
        ]
        fitted = fit_rows(up_next_items(events, today, now, limit=None), 4, LIST_LIMIT)
        shown = [row for row in fitted if row[0] == "event"]
        more = [row for row in fitted if row[0] == "more"]
        self.assertLessEqual(measure_rows(fitted), LIST_LIMIT)
        self.assertEqual(len(more), 1)
        self.assertEqual(len(shown) + more[0][1], 6)
        self.assertLess(len(shown), 4)

    def test_slice_rows_scrolls_through_busy_day_and_keeps_empty_today_note(self):
        today = date(2026, 11, 23)
        now = datetime(2026, 11, 23, 8, 0, tzinfo=timezone.utc)
        events = [_timed(today, 9 + index, 0, 9 + index, 30, f"T{index}") for index in range(7)]
        events.append(_timed(date(2026, 11, 24), 10, 0, 11, 0, "Next"))
        full = up_next_items(events, today, now, limit=None, today_label=False)

        out, above, below, hidden = slice_rows(full, 0, 5, 400)
        self.assertEqual([_label(r) for r in out], ["Today", "T0", "T1", "T2", "T3", "T4"])
        self.assertEqual((above, below), (0, 3))
        self.assertEqual(sum(1 for r in hidden if r[2] == today), 2)

        out2, above2, below2, _hidden2 = slice_rows(full, 3, 5, 400)
        self.assertEqual([_label(r) for r in out2], ["Today", "T3", "T4", "T5", "T6", "Tomorrow", "Next"])
        self.assertEqual((above2, below2), (3, 0))

        # Empty today keeps the "No more events today" note at scroll 0.
        only_tomorrow = [_timed(date(2026, 11, 24), 10, 0, 11, 0, "Only")]
        full_empty = up_next_items(only_tomorrow, today, now, limit=None, today_label=False)
        out3, above3, below3, _h3 = slice_rows(full_empty, 0, 5, 400)
        self.assertEqual([_label(r) for r in out3], ["No more events today", "Tomorrow", "Only"])
        self.assertEqual((above3, below3), (0, 0))


class WakeTests(unittest.TestCase):
    def test_the_next_wake_is_the_soonest_start_or_end_today(self):
        now = datetime(2026, 11, 23, 15, 0, tzinfo=timezone.utc)
        running = _timed(date(2026, 11, 23), 14, 0, 17, 0, "Lecture")
        later = _timed(date(2026, 11, 23), 18, 0, 19, 0, "Dinner")
        tomorrow = _timed(date(2026, 11, 24), 9, 0, 10, 0, "Sync")
        self.assertEqual(next_wake(now, [running, later, tomorrow]), running.end)
        self.assertEqual(
            next_wake(now, [tomorrow]),
            datetime(2026, 11, 24, tzinfo=timezone.utc),
        )

    def test_an_end_after_midnight_waits_until_midnight(self):
        late = _timed(date(2026, 11, 23), 22, 0, 2, 0, "Night", end_day=date(2026, 11, 24))
        before = datetime(2026, 11, 23, 21, 0, tzinfo=timezone.utc)
        during = datetime(2026, 11, 23, 23, 0, tzinfo=timezone.utc)
        self.assertEqual(next_wake(before, [late]), late.start)
        self.assertEqual(next_wake(during, [late]), datetime(2026, 11, 24, tzinfo=timezone.utc))
        holiday = _all_day(date(2026, 11, 23), date(2026, 11, 23), "Holiday")
        self.assertEqual(
            next_wake(during, [holiday]),
            datetime(2026, 11, 24, tzinfo=timezone.utc),
        )

    def test_a_boundary_that_has_just_passed_is_not_the_wake(self):
        done = _timed(date(2026, 11, 23), 14, 0, 15, 0, "Lecture")
        now = done.end
        self.assertEqual(next_wake(now, [done]), datetime(2026, 11, 24, tzinfo=timezone.utc))


class FetchWindowTests(unittest.TestCase):
    def test_the_current_month_reaches_seven_days_ahead(self):
        early = date(2026, 11, 23)
        _start, end = month_fetch_bounds_naive(2026, 11, early)
        self.assertEqual(end, month_bounds_naive(2026, 11)[1])
        self.assertGreaterEqual(end, datetime(2026, 12, 1))
        last = date(2026, 11, 30)
        _start, end = month_fetch_bounds_naive(2026, 11, last)
        self.assertEqual(end, datetime(2026, 12, 8))


def _event(start, end):
    return Event("cal", "#378ADD", "Item", False, start, end, start.date(), end.date())


def _timed(day, hour, minute, end_hour, end_minute, subject, location="", end_day=None):
    start = datetime(day.year, day.month, day.day, hour, minute, tzinfo=timezone.utc)
    last_day = end_day or day
    end = datetime(last_day.year, last_day.month, last_day.day, end_hour, end_minute, tzinfo=timezone.utc)
    covered = start.date() if end <= start else (end - timedelta(microseconds=1)).date()
    return Event("cal", "#378ADD", subject, False, start, end, start.date(), covered, "", location)


def _all_day(first, last, subject):
    return Event("cal", "#1D9E75", subject, True, None, None, first, last)


def _coloured(event, colour):
    return Event(
        event.calendar_id, colour, event.subject, event.all_day, event.start, event.end,
        event.first_day, event.last_day, event.link, event.location,
    )


def _label(row):
    if row[0] == "event":
        return row[1].subject
    if row[0] == "more":
        return f"+{row[1]}"
    return row[1]


if __name__ == "__main__":
    unittest.main()

"""Sample Graph JSON becomes events. No network."""

import unittest
from datetime import date, datetime, timezone

from deskwidgets.graph import event_query, next_link, parse_event, parse_retry_after
from deskwidgets.model import CalendarInfo, PALETTE, colour_for

CAL = CalendarInfo("cal-1", "Home", "#0f6cbd")


class ParseEventTests(unittest.TestCase):
    def test_all_day_uses_the_date_part_and_excludes_the_end(self):
        event = parse_event(
            {
                "subject": "Away",
                "isAllDay": True,
                "start": {"dateTime": "2026-11-24T00:00:00.0000000", "timeZone": "UTC"},
                "end": {"dateTime": "2026-11-26T00:00:00.0000000", "timeZone": "UTC"},
            },
            CAL,
        )
        self.assertTrue(event.all_day)
        self.assertEqual(event.first_day, date(2026, 11, 24))
        self.assertEqual(event.last_day, date(2026, 11, 25))
        self.assertTrue(event.covers(date(2026, 11, 24)))
        self.assertTrue(event.covers(date(2026, 11, 25)))
        self.assertFalse(event.covers(date(2026, 11, 26)))
        self.assertFalse(event.covers(date(2026, 11, 23)))
        self.assertEqual(event.clock(date(2026, 11, 24)), "All day")
        self.assertEqual(event.link, "")

    def test_web_link_is_kept_and_ignored_when_it_is_not_text(self):
        event = parse_event(
            {
                "subject": "Meet",
                "isAllDay": False,
                "start": {"dateTime": "2026-11-24T09:00:00.0000000", "timeZone": "UTC"},
                "end": {"dateTime": "2026-11-24T10:00:00.0000000", "timeZone": "UTC"},
                "webLink": "https://outlook.live.com/calendar/item/1",
            },
            CAL,
        )
        self.assertEqual(event.link, "https://outlook.live.com/calendar/item/1")
        missing = parse_event(
            {
                "subject": "Meet",
                "isAllDay": False,
                "start": {"dateTime": "2026-11-24T09:00:00.0000000", "timeZone": "UTC"},
                "end": {"dateTime": "2026-11-24T10:00:00.0000000", "timeZone": "UTC"},
                "webLink": 12,
            },
            CAL,
        )
        self.assertEqual(missing.link, "")

    def test_timed_event_crossing_midnight_shows_on_both_local_days(self):
        start_local = datetime(2026, 11, 24, 23, 30).astimezone()
        end_local = datetime(2026, 11, 25, 0, 30).astimezone()
        event = parse_event(
            {
                "subject": "Late",
                "isAllDay": False,
                "start": {"dateTime": _utc_text(start_local), "timeZone": "UTC"},
                "end": {"dateTime": _utc_text(end_local), "timeZone": "UTC"},
            },
            CAL,
        )
        self.assertFalse(event.all_day)
        self.assertEqual(event.start, start_local)
        self.assertEqual(event.first_day, date(2026, 11, 24))
        self.assertEqual(event.last_day, date(2026, 11, 25))
        self.assertEqual(event.clock(date(2026, 11, 24)), "From 23:30")
        self.assertEqual(event.clock(date(2026, 11, 25)), "Until 00:30")

    def test_location_link_becomes_teams_or_online(self):
        def place(name):
            row = {
                "subject": "Call",
                "isAllDay": False,
                "start": {"dateTime": "2026-11-24T14:00:00.0000000", "timeZone": "UTC"},
                "end": {"dateTime": "2026-11-24T15:00:00.0000000", "timeZone": "UTC"},
                "location": {"displayName": name},
            }
            return parse_event(row, CAL).location

        self.assertEqual(place("https://teams.microsoft.com/l/meetup-join/abc"), "Teams")
        self.assertEqual(place("https://teams.live.com/meet/123"), "Teams")
        self.assertEqual(place("https://zoom.us/j/42"), "Online")
        self.assertEqual(place("www.example.com/room"), "Online")
        self.assertEqual(place("Room 5"), "Room 5")

    def test_location_keeps_only_the_display_name(self):
        event = parse_event(
            {
                "subject": "Talk",
                "isAllDay": False,
                "start": {"dateTime": "2026-11-24T14:00:00.0000000", "timeZone": "UTC"},
                "end": {"dateTime": "2026-11-24T16:00:00.0000000", "timeZone": "UTC"},
                "location": {
                    "displayName": " Main Hall ",
                    "locationType": "default",
                    "address": {"city": "Stockholm"},
                    "coordinates": {"latitude": 59.3, "longitude": 18.0},
                },
            },
            CAL,
        )
        self.assertEqual(event.location, "Main Hall")
        self.assertFalse(hasattr(event, "address"))
        blank = parse_event(
            {
                "subject": "Talk",
                "isAllDay": False,
                "start": {"dateTime": "2026-11-24T14:00:00.0000000", "timeZone": "UTC"},
                "end": {"dateTime": "2026-11-24T16:00:00.0000000", "timeZone": "UTC"},
                "location": "Main Hall",
            },
            CAL,
        )
        self.assertEqual(blank.location, "")
        missing = parse_event(
            {
                "subject": "Talk",
                "isAllDay": False,
                "start": {"dateTime": "2026-11-24T14:00:00.0000000", "timeZone": "UTC"},
                "end": {"dateTime": "2026-11-24T16:00:00.0000000", "timeZone": "UTC"},
            },
            CAL,
        )
        self.assertEqual(missing.location, "")

    def test_a_link_place_becomes_teams_or_online(self):
        cases = (
            ("https://teams.microsoft.com/l/meetup-join/example", "Teams"),
            ("https://teams.live.com/meet/example?p=1", "Teams"),
            ("www.teams.microsoft.com/l/meetup-join/example", "Teams"),
            ("HTTPS://TEAMS.LIVE.COM/meet/example", "Teams"),
            ("https://contoso.example/join/example", "Online"),
            ("www.example.com/meeting", "Online"),
            ("Join: https://teams.microsoft.com/l/meetup-join/example", "Teams"),
        )
        for name, expected in cases:
            event = parse_event(_timed(name), CAL)
            self.assertEqual(event.location, expected)
            self.assertNotIn("://", event.location)
            self.assertFalse(event.location.lower().startswith("www."))

    def test_the_query_asks_for_the_place_and_not_the_body(self):
        fields = set(event_query("a", "b")["$select"].split(","))
        self.assertEqual(
            fields,
            {"subject", "start", "end", "isAllDay", "webLink", "location"},
        )

    def test_colour_falls_back_to_the_palette_by_list_order(self):
        self.assertEqual(colour_for("", 0), PALETTE[0])
        self.assertEqual(colour_for(None, 3), PALETTE[3])
        self.assertEqual(colour_for("auto", 1), PALETTE[1])
        self.assertEqual(colour_for("C43E1C", 4), "#c43e1c")
        self.assertEqual(colour_for("#0F6CBD", 0), "#0f6cbd")


class PagingTests(unittest.TestCase):
    def test_next_link_must_stay_on_graph(self):
        self.assertEqual(
            next_link({"@odata.nextLink": "https://graph.microsoft.com/v1.0/me/calendars?$skiptoken=2"}),
            "https://graph.microsoft.com/v1.0/me/calendars?$skiptoken=2",
        )
        self.assertIsNone(next_link({"@odata.nextLink": "http://graph.microsoft.com/v1.0/me/calendars"}))
        self.assertIsNone(next_link({"@odata.nextLink": "https://example.com/next"}))
        self.assertIsNone(next_link({}))

    def test_pages_follow_next_link_once_and_stop(self):
        second = "https://graph.microsoft.com/v1.0/me/calendars?$skiptoken=2"
        pages = {
            second: {
                "value": [{"n": 2}],
                "@odata.nextLink": second,
            }
        }
        seen = []

        def fetch(url):
            seen.append(url)
            return pages[url]

        rows = _collect({"value": [{"n": 1}], "@odata.nextLink": second}, fetch)
        self.assertEqual(rows, [{"n": 1}, {"n": 2}])
        self.assertEqual(seen, [second])


class RetryAfterTests(unittest.TestCase):
    def test_delta_seconds_are_capped(self):
        self.assertEqual(parse_retry_after("0"), 0)
        self.assertEqual(parse_retry_after("15"), 15)
        self.assertEqual(parse_retry_after("9999"), 300)
        self.assertEqual(parse_retry_after(None), 1)
        self.assertEqual(parse_retry_after("later"), 1)

    def test_http_date_is_a_delay_from_now(self):
        now = datetime(2026, 11, 23, 12, 0, tzinfo=timezone.utc)
        header = "Mon, 23 Nov 2026 12:02:00 GMT"
        self.assertEqual(parse_retry_after(header, now=now), 120)
        past = "Mon, 23 Nov 2026 11:00:00 GMT"
        self.assertEqual(parse_retry_after(past, now=now), 0)


def _timed(place):
    return {
        "subject": "Talk",
        "isAllDay": False,
        "start": {"dateTime": "2026-11-24T14:00:00.0000000", "timeZone": "UTC"},
        "end": {"dateTime": "2026-11-24T16:00:00.0000000", "timeZone": "UTC"},
        "location": {"displayName": place},
    }


def _utc_text(moment):
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.0000000")


def _collect(payload, fetch):
    rows = []
    seen = set()
    current = payload
    while isinstance(current, dict):
        value = current.get("value")
        if isinstance(value, list):
            rows.extend(value)
        link = next_link(current)
        if not link or link in seen:
            break
        seen.add(link)
        current = fetch(link)
    return rows


if __name__ == "__main__":
    unittest.main()

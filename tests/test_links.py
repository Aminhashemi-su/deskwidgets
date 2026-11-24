"""Outlook links. No network and no real launch."""

import io
import unittest
from unittest import mock
from contextlib import redirect_stderr

from deskwidgets.links import (
    CALENDAR_APP,
    WEB_CALENDAR,
    open_in_app,
    open_in_browser,
    outlook_event_url,
    web_event_url,
)
from deskwidgets.theme import pill_text_tops


class LinkTests(unittest.TestCase):
    def test_only_https_outlook_hosts_pass(self):
        self.assertEqual(
            outlook_event_url("https://outlook.live.com/calendar/item/1"),
            "https://outlook.live.com/calendar/item/1",
        )
        self.assertEqual(
            outlook_event_url("https://outlook.office.com/calendar/item/1"),
            "https://outlook.office.com/calendar/item/1",
        )
        self.assertEqual(
            outlook_event_url("https://outlook.office365.com/calendar/item/1"),
            "https://outlook.office365.com/calendar/item/1",
        )
        self.assertIsNone(outlook_event_url("http://outlook.live.com/calendar/item/1"))
        self.assertIsNone(outlook_event_url("https://example.com/calendar/item/1"))
        self.assertIsNone(outlook_event_url("ms-outlook://calendar"))
        self.assertIsNone(outlook_event_url(""))

    def test_missing_app_falls_back_to_the_event_link(self):
        calls = []

        def start(url):
            calls.append(url)
            if url == CALENDAR_APP:
                raise OSError("missing")

        open_in_app("https://outlook.office365.com/calendar/item/9", start)
        self.assertEqual(
            calls,
            [CALENDAR_APP, "https://outlook.office365.com/calendar/item/9"],
        )

    def test_more_link_falls_back_to_the_calendar_page(self):
        calls = []

        def start(url):
            calls.append(url)
            if url == CALENDAR_APP:
                raise OSError("missing")

        open_in_app(None, start)
        self.assertEqual(calls, [CALENDAR_APP, WEB_CALENDAR])

    def test_google_event_links_open_and_other_google_hosts_do_not(self):
        event = "https://calendar.google.com/calendar/event?eid=abc"
        other = "https://www.google.com/calendar/event?eid=abc"
        self.assertEqual(web_event_url(event), event)
        self.assertEqual(web_event_url(other), other)
        self.assertIsNone(web_event_url("https://accounts.google.com/o/oauth2/auth"))
        self.assertIsNone(web_event_url("http://calendar.google.com/calendar/event?eid=abc"))
        self.assertIsNone(web_event_url("https://calendar.google.com.evil.test/event"))
        calls = []

        def start(url):
            calls.append(url)
            if url == CALENDAR_APP:
                raise OSError("missing")

        open_in_browser(event, lambda url: calls.append(url))
        open_in_app(other, start)
        self.assertEqual(calls, [event, CALENDAR_APP, other])

    def test_a_strange_host_is_not_opened(self):
        calls = []
        kinds = []
        buffer = io.StringIO()
        with redirect_stderr(buffer), mock.patch("deskwidgets.links.log.record", side_effect=lambda kind, *a, **k: kinds.append((kind, a, k))):
            open_in_browser("https://example.com/secret-event", lambda url: calls.append(url))
        self.assertEqual(calls, [])
        self.assertEqual(kinds, [("badlink", (), {})])
        self.assertEqual(buffer.getvalue(), "")


class TodoAppTests(unittest.TestCase):
    def test_the_app_opens_first(self):
        from deskwidgets.links import TODO_APP, open_todo_app

        calls = []
        open_todo_app(lambda url: calls.append(url))
        self.assertEqual(calls, [TODO_APP])
        self.assertEqual(TODO_APP, "ms-todo:")

    def test_a_missing_app_falls_back_to_the_web(self):
        from deskwidgets.links import open_todo_app

        calls = []

        def start(url):
            calls.append(url)
            if url == "ms-todo:":
                raise OSError("no handler")

        open_todo_app(start)
        self.assertEqual(calls, ["ms-todo:", "https://to-do.live.com/tasks/"])

    def test_both_failing_is_quiet(self):
        from deskwidgets.links import open_todo_app

        def start(_url):
            raise OSError("nothing")

        open_todo_app(start)


class BlockLayoutTests(unittest.TestCase):
    def test_time_stays_below_a_tall_title(self):
        self.assertEqual(pill_text_tops(17, 1), (5, 23))
        self.assertEqual(pill_text_tops(20, 1), (5, 26))
        title, time = pill_text_tops(34, 2)
        self.assertGreaterEqual(time, title + 34)

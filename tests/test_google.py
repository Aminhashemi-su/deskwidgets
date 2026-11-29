"""Google calendars. No network, and no real client file."""

import json
import os
import sys
import tempfile
import threading
import unittest
from datetime import date, datetime
from unittest import mock
from urllib.parse import quote

import requests

from deskwidgets import winapi
from deskwidgets.googlecal import (
    PREFIX,
    TOKEN_URL,
    Fetch,
    GoogleCal,
    allowed,
    calendar_wait,
    is_google,
    load_client,
    menu_label,
    next_google,
    parse_event,
    present,
    read_refresh,
    write_refresh,
)
from deskwidgets.graph import CalendarLoad
from deskwidgets.model import CalendarInfo, Event, PALETTE, utc_stamp

_AUTH = "https://accounts.google.com/o/oauth2/auth"
_TOKEN = "https://oauth2.googleapis.com/token"
_SECRET = "test-client-secret"
_REFRESH = "refresh-token-value"
_ACCESS = "access-token-value"


class ClientFileTests(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.file = os.path.join(self._dir.name, "google_client.json")

    def tearDown(self):
        self._dir.cleanup()

    def test_missing_or_wrong_shape_means_no_google(self):
        self.assertIsNone(load_client(self.file))
        self._write({"web": {"client_id": "1.apps.googleusercontent.com"}})
        self.assertIsNone(load_client(self.file))
        self._write([])
        self.assertIsNone(load_client(self.file))
        self._write({"installed": "nope"})
        self.assertIsNone(load_client(self.file))

    def test_the_three_required_fields_are_exact(self):
        self._write(self._client(client_id="app.example.com"))
        self.assertIsNone(load_client(self.file))
        self._write(self._client(auth_uri="https://evil.example/auth"))
        self.assertIsNone(load_client(self.file))
        self._write(self._client(token_uri="https://evil.example/token"))
        self.assertIsNone(load_client(self.file))
        self._write(self._client(client_secret=12))
        self.assertIsNone(load_client(self.file))

    def test_a_desktop_client_is_kept_in_memory_only(self):
        self._write(self._client(project_id="test-project", redirect_uris=["http://localhost"]))
        loaded = load_client(self.file)
        installed = loaded["installed"]
        self.assertEqual(installed["client_id"], "123.apps.googleusercontent.com")
        self.assertEqual(installed["auth_uri"], _AUTH)
        self.assertEqual(installed["token_uri"], _TOKEN)
        self.assertEqual(installed["client_secret"], _SECRET)
        self.assertEqual(installed["redirect_uris"], ["http://localhost"])
        self.assertNotIn("project_id", installed)

    def _client(self, **overrides):
        installed = {
            "client_id": "123.apps.googleusercontent.com",
            "client_secret": _SECRET,
            "auth_uri": _AUTH,
            "token_uri": _TOKEN,
        }
        installed.update(overrides)
        return {"installed": installed}

    def _write(self, payload):
        with open(self.file, "w", encoding="utf-8") as handle:
            json.dump(payload, handle)


class DpapiTests(unittest.TestCase):
    def test_round_trip_and_the_file_is_not_the_token(self):
        blob = winapi.protect(b"desk-round-trip")
        self.assertNotEqual(blob, b"desk-round-trip")
        self.assertEqual(winapi.unprotect(blob), b"desk-round-trip")
        folder = tempfile.TemporaryDirectory()
        try:
            path = os.path.join(folder.name, "google_token.bin")
            write_refresh(path, _REFRESH)
            with open(path, "rb") as handle:
                raw = handle.read()
            self.assertNotIn(_REFRESH.encode("utf-8"), raw)
            self.assertEqual(read_refresh(path), _REFRESH)
            flipped = bytearray(raw)
            flipped[0] ^= 0xFF
            with open(path, "wb") as handle:
                handle.write(flipped)
            self.assertIsNone(read_refresh(path))
        finally:
            folder.cleanup()


class ParseTests(unittest.TestCase):
    def test_all_day_end_is_exclusive_and_offsets_become_local(self):
        calendar = CalendarInfo(PREFIX + "primary", "Home", "#9fe1e7")
        all_day = parse_event(
            {
                "status": "confirmed",
                "summary": "Trip",
                "start": {"date": "2026-11-24"},
                "end": {"date": "2026-11-26"},
                "htmlLink": "https://calendar.google.com/calendar/event?eid=1",
            },
            calendar,
        )
        self.assertTrue(all_day.all_day)
        self.assertEqual(all_day.first_day, date(2026, 11, 24))
        self.assertEqual(all_day.last_day, date(2026, 11, 25))
        self.assertFalse(all_day.covers(date(2026, 11, 26)))
        self.assertEqual(all_day.calendar_id, PREFIX + "primary")
        self.assertEqual(all_day.link, "https://calendar.google.com/calendar/event?eid=1")

        start = datetime.fromisoformat("2026-11-24T08:00:00+00:00").astimezone()
        end = datetime.fromisoformat("2026-11-24T09:30:00+01:00").astimezone()
        timed = parse_event(
            {
                "status": "confirmed",
                "summary": "Call",
                "start": {"dateTime": "2026-11-24T08:00:00Z"},
                "end": {"dateTime": "2026-11-24T09:30:00+01:00"},
            },
            calendar,
        )
        self.assertFalse(timed.all_day)
        self.assertEqual(timed.start, start)
        self.assertEqual(timed.end, end)
        self.assertIsNone(
            parse_event(
                {
                    "status": "confirmed",
                    "summary": "Bare",
                    "start": {"dateTime": "2026-11-24T08:00:00"},
                    "end": {"dateTime": "2026-11-24T09:00:00"},
                },
                calendar,
            )
        )

    def test_cancelled_rows_are_skipped_and_links_are_not_shown_as_urls(self):
        calendar = CalendarInfo(PREFIX + "primary", "Home", "#9fe1e7")
        self.assertIsNone(
            parse_event(
                {
                    "status": "cancelled",
                    "summary": "Gone",
                    "start": {"date": "2026-11-24"},
                    "end": {"date": "2026-11-25"},
                },
                calendar,
            )
        )

        def place(location):
            event = parse_event(
                {
                    "status": "confirmed",
                    "summary": "Meet",
                    "location": location,
                    "start": {"dateTime": "2026-11-24T08:00:00Z"},
                    "end": {"dateTime": "2026-11-24T09:00:00Z"},
                },
                calendar,
            )
            return event.location

        self.assertEqual(place("https://teams.microsoft.com/l/meetup-join/abc"), "Teams")
        self.assertEqual(place("https://meet.google.com/abc-defg-hij"), "Online")
        self.assertEqual(place("Room 4"), "Room 4")


class MenuTests(unittest.TestCase):
    def test_labels(self):
        self.assertEqual(menu_label("connect"), ("Connect Google Calendar\u2026", "normal"))
        # While connecting, the item cancels the browser sign-in.
        self.assertEqual(menu_label("connecting"), ("Cancel Google sign-in", "normal"))
        self.assertEqual(menu_label("reconnect"), ("Reconnect Google Calendar\u2026", "normal"))
        self.assertEqual(menu_label("disconnect"), ("Disconnect Google", "normal"))
        self.assertEqual(menu_label(None), (None, "disabled"))


class AllowTests(unittest.TestCase):
    def test_only_the_two_google_hosts(self):
        self.assertTrue(allowed("https://oauth2.googleapis.com/token"))
        self.assertTrue(allowed("https://www.googleapis.com/calendar/v3/users/me/calendarList"))
        self.assertFalse(allowed("http://www.googleapis.com/calendar/v3/users/me/calendarList"))
        self.assertFalse(allowed("https://googleapis.com/calendar/v3/x"))
        self.assertFalse(allowed("https://graph.microsoft.com/v1.0/me/calendars"))
        self.assertFalse(allowed("https://evil.example/token"))
        self.assertFalse(allowed("https://www.googleapis.com.evil.test/calendar"))
        self.assertFalse(allowed("https://user:pass@www.googleapis.com/calendar/v3/users/me/calendarList"))

    def test_a_stray_host_is_not_requested(self):
        session = _Session([])
        google, _path = _google(self, session)
        self.assertIsNone(google._request("GET", "https://evil.example/x", "token", None, None))
        self.assertEqual(session.calls, [])


class FailureTests(unittest.TestCase):
    def test_invalid_grant_deletes_the_token_and_does_not_touch_calendars(self):
        session = _Session([(400, {"error": "invalid_grant"})])
        google, path, kinds = _connected(self, session)
        result = google.fetch(datetime(2026, 11, 1), datetime(2026, 12, 1), set())
        self.assertEqual(result.kind, "reconnect")
        self.assertIsNone(google.refresh)
        self.assertTrue(google.auth_lost)
        self.assertFalse(os.path.exists(path))
        self.assertEqual(kinds, [("google_auth", 400)])
        self.assertEqual(len(session.calls), 1)
        method, url, kwargs = session.calls[0]
        self.assertEqual((method, url), ("POST", TOKEN_URL))
        self.assertEqual(kwargs["timeout"], (5, 15))
        self.assertFalse(kwargs["allow_redirects"])
        self.assertEqual(kwargs["data"]["grant_type"], "refresh_token")
        self.assertEqual(kwargs["data"]["refresh_token"], _REFRESH)
        self.assertTrue(allowed(url))

    def test_other_failures_keep_the_token(self):
        session = _Session([(503, {"error": "unavailable"})])
        google, path, kinds = _connected(self, session)
        result = google.fetch(datetime(2026, 11, 1), datetime(2026, 12, 1), set())
        self.assertEqual(result.kind, "error")
        self.assertFalse(google.auth_lost)
        self.assertEqual(read_refresh(path), _REFRESH)
        self.assertEqual(kinds, [("google", 503)])

    def test_a_google_error_does_not_drop_outlook_events(self):
        outlook_event = _event("ms-1", date(2026, 11, 24))
        google_event = _event(PREFIX + "g-1", date(2026, 11, 24))
        outlook = CalendarLoad([CalendarInfo("ms-1", "Calendar", PALETTE[0])], [outlook_event], ())
        google = CalendarLoad(
            [CalendarInfo(PREFIX + "g-1", "Google", PALETTE[1])],
            [google_event],
            (),
        )
        kept = next_google(google, _fetch("error"), False)
        kind, view = present(True, outlook, kept)
        self.assertEqual(kind, "ok")
        self.assertEqual([item.calendar_id for item in view.events], ["ms-1", PREFIX + "g-1"])
        kind, view = present(False, outlook, kept)
        self.assertEqual(kind, "stale")
        self.assertEqual([item.calendar_id for item in view.events], ["ms-1", PREFIX + "g-1"])
        kind, view = present(False, None, kept)
        self.assertEqual(kind, "ok")
        self.assertEqual([item.calendar_id for item in view.events], [PREFIX + "g-1"])
        self.assertIsNone(next_google(google, _fetch("reconnect"), False))
        self.assertEqual(present(False, None, None), ("err", None))


class BackoffTests(unittest.TestCase):
    def test_a_google_failure_climbs_and_a_success_clears_it(self):
        """Outlook stays on screen either way. The timer follows the failure."""
        outlook_event = _event("ms-1", date(2026, 11, 24))
        google_event = _event(PREFIX + "g-1", date(2026, 11, 24))
        outlook = CalendarLoad(
            [CalendarInfo("ms-1", "Calendar", PALETTE[0])], [outlook_event], ()
        )
        previous = CalendarLoad(
            [CalendarInfo(PREFIX + "g-1", "Google", PALETTE[1])],
            [google_event],
            (),
        )
        failed = Fetch("error", status=0)
        kept = next_google(previous, failed, False)
        kind, view = present(True, outlook, kept)
        self.assertEqual(kind, "ok")
        self.assertEqual(
            [item.calendar_id for item in view.events], ["ms-1", PREFIX + "g-1"]
        )
        kind, view = present(False, outlook, kept)
        self.assertEqual(kind, "stale")
        self.assertEqual(
            [item.calendar_id for item in view.events], ["ms-1", PREFIX + "g-1"]
        )
        normal = 600
        self.assertEqual(calendar_wait(True, failed, 0, 200, None, normal), (60, 1))
        self.assertEqual(calendar_wait(True, failed, 1, 200, None, normal), (120, 2))
        self.assertEqual(calendar_wait(True, failed, 2, 200, None, normal), (300, 3))
        self.assertEqual(calendar_wait(True, failed, 3, 200, None, normal), (600, 4))
        self.assertEqual(calendar_wait(True, Fetch("ok"), 4, 200, None, normal), (normal, 0))
        self.assertEqual(calendar_wait(True, Fetch("skip"), 2, 200, None, normal), (normal, 0))
        self.assertEqual(calendar_wait(True, None, 0, 200, None, normal), (normal, 0))
        self.assertEqual(calendar_wait(False, Fetch("ok"), 0, 500, None, normal), (60, 1))
        # A Google 503 carries no Retry-After here: back off, never retry every second.
        self.assertEqual(
            calendar_wait(True, Fetch("error", status=503), 2, 200, 30, normal), (300, 3)
        )


class CauseTests(unittest.TestCase):
    def test_a_missing_token_form_is_its_own_log(self):
        google, path, kinds = _connected(self, _Session([]))
        google._config = {"installed": {}}
        self.assertIsNone(google._ensure_access())
        self.assertEqual(kinds, [("google_token", 0)])
        self.assertEqual(read_refresh(path), _REFRESH)
        self.assertNotIn(_REFRESH, _logged(kinds))

    def test_a_transport_error_is_not_an_http_status(self):
        google, path, kinds = _connected(self, _Raising(requests.ConnectionError("down")))
        result = google.fetch(datetime(2026, 11, 1), datetime(2026, 12, 1), set())
        self.assertEqual(result.kind, "error")
        self.assertEqual(result.status, 0)
        self.assertEqual(kinds, [("google_net", 0)])
        self.assertEqual(read_refresh(path), _REFRESH)
        self.assertIsNone(google._access)

    def test_an_unexpected_failure_stays_inside_fetch(self):
        google, _path, kinds = _connected(
            self, _Raising(RuntimeError("https://secret.example/token"))
        )
        result = google.fetch(datetime(2026, 11, 1), datetime(2026, 12, 1), set())
        self.assertEqual(result.kind, "error")
        self.assertEqual(kinds, [("google_error", 0)])
        self.assertNotIn("secret", _logged(kinds))
        self.assertNotIn("http", _logged(kinds))


class RaceTests(unittest.TestCase):
    def test_sign_in_during_the_exchange_retries_with_the_new_token(self):
        new_token = "1//new-refresh-token"
        gate = _Gate(
            [
                (200, {"access_token": "stale-access", "expires_in": 3600}),
                (200, {"access_token": "fresh-access", "expires_in": 3600}),
                (200, {"items": [{"id": "g@gmail.com", "summary": "G", "selected": True}]}),
                (200, {"items": []}),
            ]
        )
        google, path, kinds = _connected(self, gate)
        thread, box = _fetch_on_a_thread(self, google, gate)
        google.remember(new_token)
        gate.release.set()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(len(box), 1)
        self.assertEqual(box[0].kind, "ok")
        self.assertEqual(google.refresh, new_token)
        self.assertEqual(google._access, "fresh-access")
        self.assertEqual(read_refresh(path), new_token)
        self.assertEqual(kinds, [("google_race", 0)])
        self.assertNotIn(new_token, _logged(kinds))
        self.assertNotIn("fresh-access", _logged(kinds))
        self.assertNotIn("stale-access", _logged(kinds))
        posted = [
            kwargs["data"]["refresh_token"]
            for method, _url, kwargs in gate.calls
            if method == "POST"
        ]
        self.assertEqual(posted, [_REFRESH, new_token])
        auths = [
            kwargs["headers"].get("Authorization")
            for method, _url, kwargs in gate.calls
            if method == "GET"
        ]
        self.assertEqual(auths, ["Bearer fresh-access", "Bearer fresh-access"])
        with open(path, "rb") as handle:
            blob = handle.read()
        self.assertNotIn(new_token.encode("utf-8"), blob)
        self.assertNotIn(b"fresh-access", blob)
        self.assertNotIn(b"stale-access", blob)

    def test_disconnect_during_the_exchange_ignores_a_stale_invalid_grant(self):
        gate = _Gate([(400, {"error": "invalid_grant"})])
        google, path, kinds = _connected(self, gate)
        thread, box = _fetch_on_a_thread(self, google, gate)
        google.clear()
        gate.release.set()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(box[0].kind, "error")
        self.assertFalse(google.auth_lost)
        self.assertIsNone(google.refresh)
        self.assertFalse(os.path.exists(path))
        self.assertEqual(kinds, [("google_race", 0)])
        self.assertNotIn(_REFRESH, _logged(kinds))


class FetchTests(unittest.TestCase):
    def test_hidden_ids_are_prefixed_and_not_requested(self):
        shown = "shown@gmail.com"
        hidden = "hidden@gmail.com"
        session = _Session(
            [
                (200, {"access_token": _ACCESS, "expires_in": 3600}),
                (
                    200,
                    {
                        "items": [
                            {"id": shown, "summary": "Shown", "backgroundColor": "#9FE1E7", "selected": True},
                            {"id": hidden, "summary": "Hidden", "selected": True},
                        ],
                        "nextPageToken": "page-2",
                    },
                ),
                (200, {"items": [{"id": "more@gmail.com", "summary": "More", "selected": True}]}),
                (
                    200,
                    {
                        "items": [
                            {
                                "status": "confirmed",
                                "summary": "Standup",
                                "location": "https://meet.google.com/abc",
                                "htmlLink": "https://www.google.com/calendar/event?eid=1",
                                "start": {"dateTime": "2026-11-24T08:00:00Z"},
                                "end": {"dateTime": "2026-11-24T09:00:00Z"},
                            },
                            {
                                "status": "cancelled",
                                "summary": "Skip",
                                "start": {"date": "2026-11-24"},
                                "end": {"date": "2026-11-25"},
                            },
                        ]
                    },
                ),
                (404, {}),
            ]
        )
        google, path, kinds = _connected(self, session)
        start = datetime(2026, 11, 1)
        end = datetime(2026, 12, 1)
        result = google.fetch(start, end, {PREFIX + hidden})
        self.assertEqual(result.kind, "ok")
        self.assertEqual(
            [item.id for item in result.load.calendars],
            [PREFIX + shown, PREFIX + hidden, PREFIX + "more@gmail.com"],
        )
        self.assertEqual(result.load.calendars[0].colour, "#9fe1e7")
        self.assertEqual(result.load.calendars[1].colour, PALETTE[1])
        self.assertEqual(len(result.load.events), 1)
        self.assertEqual(result.load.events[0].calendar_id, PREFIX + shown)
        self.assertEqual(result.load.events[0].location, "Online")
        self.assertTrue(is_google(result.load.events[0].calendar_id))
        self.assertNotEqual(PREFIX + shown, shown)

        urls = [url for _method, url, _kwargs in session.calls]
        self.assertTrue(all(allowed(url) for url in urls))
        event_urls = [url for url in urls if "/events" in url]
        self.assertEqual(
            event_urls,
            [
                "https://www.googleapis.com/calendar/v3/calendars/{0}/events".format(
                    quote(shown, safe="")
                ),
                "https://www.googleapis.com/calendar/v3/calendars/{0}/events".format(
                    quote("more@gmail.com", safe="")
                ),
            ],
        )
        self.assertNotIn(quote(hidden, safe=""), "".join(event_urls))
        listed = [kwargs for method, url, kwargs in session.calls if method == "GET" and url.endswith("calendarList")]
        self.assertEqual(listed[0]["params"]["fields"], "items(id,summary,backgroundColor,selected),nextPageToken")
        self.assertEqual(listed[1]["params"]["pageToken"], "page-2")
        event_params = [kwargs["params"] for method, url, kwargs in session.calls if "/events" in url][0]
        self.assertEqual(event_params["timeMin"], utc_stamp(start))
        self.assertEqual(event_params["timeMax"], utc_stamp(end))
        self.assertTrue(event_params["timeMin"].endswith("Z"))
        self.assertEqual(event_params["singleEvents"], "true")
        self.assertEqual(event_params["orderBy"], "startTime")
        self.assertEqual(event_params["maxResults"], "250")
        self.assertEqual(
            event_params["fields"],
            "items(status,summary,start,end,location,htmlLink,eventType,"
            "attendees(self,responseStatus)),nextPageToken",
        )
        self.assertEqual(event_params["maxAttendees"], "1")
        self.assertNotIn("description", event_params["fields"])
        # Only the user's own reply is read (to skip declined meetings): no other people's
        # emails or names are ever requested.
        self.assertNotIn("email", event_params["fields"])
        self.assertNotIn("displayName", event_params["fields"])
        self.assertNotIn("organizer", event_params["fields"])
        with open(path, "rb") as handle:
            raw = handle.read()
        self.assertNotIn(_ACCESS.encode("utf-8"), raw)
        self.assertEqual(read_refresh(path), _REFRESH)
        self.assertEqual(kinds, [("google", 404)])
        self.assertEqual(session.calls[0][2]["timeout"], (5, 15))

        session.replies.append((200, {"items": []}))
        before = len(session.calls)
        again = google.fetch(start, end, {PREFIX + hidden})
        self.assertEqual(again.kind, "ok")
        methods = [method for method, _url, _kwargs in session.calls[before:]]
        self.assertNotIn("POST", methods)


class ImportTests(unittest.TestCase):
    def test_the_oauth_library_is_not_imported_yet(self):
        self.assertNotIn("google_auth_oauthlib", sys.modules)
        self.assertNotIn("google_auth_oauthlib.flow", sys.modules)


def _event(calendar_id, day):
    return Event(calendar_id, PALETTE[0], "Item", True, None, None, day, day, "", "")


def _fetch(kind):
    return Fetch(kind)


def _logged(kinds):
    return " ".join(kind for kind, _status in kinds)


def _fetch_on_a_thread(test, google, gate):
    box = []

    def run():
        box.append(google.fetch(datetime(2026, 11, 1), datetime(2026, 12, 1), set()))

    thread = threading.Thread(target=run)
    thread.start()
    test.addCleanup(gate.release.set)
    test.addCleanup(lambda: thread.join(5))
    test.assertTrue(gate.entered.wait(5))
    return thread, box


def _google(test, session, folder=None):
    if folder is None:
        folder = tempfile.TemporaryDirectory()
        test.addCleanup(folder.cleanup)
    client = os.path.join(folder.name, "google_client.json")
    token = os.path.join(folder.name, "google_token.bin")
    with open(client, "w", encoding="utf-8") as handle:
        json.dump(
            {
                "installed": {
                    "client_id": "123.apps.googleusercontent.com",
                    "client_secret": _SECRET,
                    "auth_uri": _AUTH,
                    "token_uri": _TOKEN,
                }
            },
            handle,
        )
    return GoogleCal(session, client, token), token


def _connected(test, session):
    google, path = _google(test, session)
    write_refresh(path, _REFRESH)
    google.refresh = _REFRESH
    kinds = []

    def record(kind, status=None, request_id=None, **_kwargs):
        kinds.append((kind, status))

    patch = mock.patch("deskwidgets.googlecal.log.record", side_effect=record)
    patch.start()
    test.addCleanup(patch.stop)
    return google, path, kinds


class _Session:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        status, payload = self.replies.pop(0)
        return _Response(status, payload)


class _Raising:
    def __init__(self, error):
        self._error = error

    def request(self, method, url, **kwargs):
        raise self._error


class _Gate:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []
        self.entered = threading.Event()
        self.release = threading.Event()

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        if len(self.calls) == 1:
            self.entered.set()
            self.release.wait(5)
        status, payload = self.replies.pop(0)
        return _Response(status, payload)


class _Response:
    def __init__(self, status, payload):
        self.status_code = status
        self._payload = payload
        self.headers = {}

    def json(self):
        return self._payload

"""Built-in Google sign-in: PKCE, the loopback listener, and the code exchange. No network."""

import json
import os
import socket
import tempfile
import threading
import time
import unittest
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from deskwidgets import googlecal
from deskwidgets.googlecal import GoogleCal

_CLIENT = {
    "installed": {
        "client_id": "123.apps.googleusercontent.com",
        "client_secret": "test-client-secret",
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token",
    }
}


def _get(port, path):
    """One raw GET to the listener; returns the status line."""
    with socket.create_connection(("127.0.0.1", port), timeout=5) as conn:
        conn.sendall(f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n".encode("ascii"))
        data = b""
        while True:
            chunk = conn.recv(4096)
            if not chunk:
                break
            data += chunk
    return data.split(b"\r\n", 1)[0].decode("ascii")


class PkceTests(unittest.TestCase):
    def test_challenge_matches_rfc_7636_example(self):
        verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
        self.assertEqual(googlecal._code_challenge(verifier), "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM")

    def test_verifier_length_and_alphabet(self):
        verifier = googlecal._code_verifier()
        self.assertTrue(43 <= len(verifier) <= 128)
        self.assertRegex(verifier, r"^[A-Za-z0-9_-]+$")

    def test_sign_in_url_asks_for_read_only_calendar_offline_with_pkce(self):
        url = googlecal.sign_in_url("cid", "http://127.0.0.1:5555/", "st", "ch")
        parts = urlsplit(url)
        self.assertEqual(f"{parts.scheme}://{parts.netloc}{parts.path}", "https://accounts.google.com/o/oauth2/auth")
        query = {k: v[0] for k, v in parse_qs(parts.query).items()}
        self.assertEqual(query["scope"], "https://www.googleapis.com/auth/calendar.readonly")
        self.assertEqual(query["code_challenge_method"], "S256")
        self.assertEqual(query["access_type"], "offline")
        self.assertEqual(query["redirect_uri"], "http://127.0.0.1:5555/")
        self.assertEqual((query["state"], query["code_challenge"], query["client_id"]), ("st", "ch", "cid"))


class ListenerTests(unittest.TestCase):
    def _wait_in_thread(self, state, seconds=10):
        listener = googlecal._listen()
        self.addCleanup(listener.close)
        port = listener.getsockname()[1]
        box = []
        thread = threading.Thread(
            target=lambda: box.append(googlecal._wait_for_code(listener, state, time.monotonic() + seconds))
        )
        thread.start()
        self.addCleanup(lambda: thread.join(15))
        return port, thread, box

    def test_listens_on_loopback_only(self):
        listener = googlecal._listen()
        try:
            self.assertEqual(listener.getsockname()[0], "127.0.0.1")
        finally:
            listener.close()

    def test_ignores_other_requests_and_accepts_only_the_matching_state(self):
        port, thread, box = self._wait_in_thread("good-state")
        self.assertEqual(_get(port, "/favicon.ico"), "HTTP/1.1 404 Not Found")
        self.assertEqual(_get(port, "/?state=forged&code=evil"), "HTTP/1.1 404 Not Found")
        self.assertEqual(_get(port, "/?state=good-state&code=the-code"), "HTTP/1.1 200 OK")
        thread.join(5)
        self.assertEqual(box, ["the-code"])

    def test_a_refusal_ends_the_wait_without_a_code(self):
        port, thread, box = self._wait_in_thread("s")
        self.assertEqual(_get(port, "/?state=s&error=access_denied"), "HTTP/1.1 200 OK")
        thread.join(5)
        self.assertEqual(box, [None])

    def test_malformed_requests_are_refused_without_ending_the_wait(self):
        port, thread, box = self._wait_in_thread("good")
        self.assertEqual(_get(port, "/?state=%C3%A9"), "HTTP/1.1 404 Not Found")  # non-ASCII state
        self.assertEqual(_get(port, "//[x/?state=a"), "HTTP/1.1 400 Bad Request")  # bad URL
        self.assertEqual(_get(port, "/?state=good&code=c"), "HTTP/1.1 200 OK")
        thread.join(5)
        self.assertEqual(box, ["c"])

    def test_idle_and_trickling_connections_do_not_delay_the_redirect(self):
        port, thread, box = self._wait_in_thread("good")
        idle = [socket.create_connection(("127.0.0.1", port)) for _ in range(3)]
        trickle = socket.create_connection(("127.0.0.1", port))
        trickle.sendall(b"G")
        self.addCleanup(lambda: [s.close() for s in idle + [trickle]])
        started = time.monotonic()
        self.assertEqual(_get(port, "/?state=good&code=c"), "HTTP/1.1 200 OK")
        thread.join(5)
        self.assertLess(time.monotonic() - started, 2.0)
        self.assertEqual(box, ["c"])

    def test_cancel_ends_the_wait(self):
        listener = googlecal._listen()
        self.addCleanup(listener.close)
        cancel = threading.Event()
        threading.Timer(0.3, cancel.set).start()
        started = time.monotonic()
        self.assertIsNone(googlecal._wait_for_code(listener, "s", time.monotonic() + 30, cancel))
        self.assertLess(time.monotonic() - started, 3.0)

    def test_times_out(self):
        listener = googlecal._listen()
        try:
            self.assertIsNone(googlecal._wait_for_code(listener, "s", time.monotonic() + 1.2))
        finally:
            listener.close()


class _TokenSession:
    def __init__(self):
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        body = json.dumps({"access_token": "acc", "expires_in": 3600, "refresh_token": "refresh-1"})
        response = mock.Mock(status_code=200)
        response.json = lambda: json.loads(body)
        return response


class SignInFlowTests(unittest.TestCase):
    def test_browser_round_trip_exchanges_the_code_with_the_verifier(self):
        session = _TokenSession()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        google = GoogleCal(session, os.path.join(folder.name, "none.json"),
                           os.path.join(folder.name, "t.bin"), bundled_file=None)
        opened = []

        def browser(url):
            # Play Google: redirect the browser back to the app's loopback address.
            opened.append(url)
            query = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
            port = urlsplit(query["redirect_uri"]).port
            threading.Thread(
                target=lambda: _get(port, "/?state={0}&code=auth-code".format(query["state"]))
            ).start()

        with mock.patch.object(googlecal, "_open_browser", browser):
            refresh = google._browser_sign_in(_CLIENT)
        self.assertEqual(refresh, "refresh-1")
        method, url, kwargs = session.calls[0]
        form = kwargs["data"]
        query = {k: v[0] for k, v in parse_qs(urlsplit(opened[0]).query).items()}
        self.assertEqual((method, url), ("POST", "https://oauth2.googleapis.com/token"))
        self.assertEqual(form["grant_type"], "authorization_code")
        self.assertEqual(form["code"], "auth-code")
        self.assertEqual(form["redirect_uri"], query["redirect_uri"])
        self.assertEqual(googlecal._code_challenge(form["code_verifier"]), query["code_challenge"])
        self.assertEqual(form["client_secret"], "test-client-secret")


class ClientSourceTests(unittest.TestCase):
    def test_bundled_client_is_used_and_a_user_file_overrides_it(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        bundled = os.path.join(folder.name, "bundled.json")
        user = os.path.join(folder.name, "user.json")
        with open(bundled, "w", encoding="utf-8") as handle:
            json.dump(_CLIENT, handle)
        token = os.path.join(folder.name, "t.bin")
        google = GoogleCal(None, user, token, bundled_file=bundled)
        self.assertEqual(google.client()["installed"]["client_id"], "123.apps.googleusercontent.com")
        mine = json.loads(json.dumps(_CLIENT))
        mine["installed"]["client_id"] = "999.apps.googleusercontent.com"
        with open(user, "w", encoding="utf-8") as handle:
            json.dump(mine, handle)
        self.assertEqual(GoogleCal(None, user, token, bundled_file=bundled).client()["installed"]["client_id"],
                         "999.apps.googleusercontent.com")

    def test_no_client_is_remembered_without_rereading_disk(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        google = GoogleCal(None, os.path.join(folder.name, "a.json"), os.path.join(folder.name, "t.bin"),
                           bundled_file=os.path.join(folder.name, "b.json"))
        with mock.patch.object(googlecal, "load_client", wraps=googlecal.load_client) as loader:
            self.assertIsNone(google.client())
            self.assertIsNone(google.client())
            self.assertIsNone(google.menu_state())
        self.assertEqual(loader.call_count, 2)  # user file + bundled file, once


if __name__ == "__main__":
    unittest.main()


class EventFilterTests(unittest.TestCase):
    def test_unticked_calendars_declined_meetings_and_working_location_are_left_out(self):
        from deskwidgets.model import CalendarInfo

        self.assertIsNotNone(googlecal._calendar({"id": "a@x", "summary": "A", "selected": True}, 0))
        self.assertIsNone(googlecal._calendar({"id": "h@x", "summary": "Holidays"}, 0))
        self.assertIsNone(googlecal._calendar({"id": "h@x", "summary": "Holidays", "selected": False}, 0))
        cal = CalendarInfo("google:a@x", "A", "#378add")
        base = {"status": "confirmed", "summary": "Sync",
                "start": {"dateTime": "2026-11-24T08:00:00Z"}, "end": {"dateTime": "2026-11-24T09:00:00Z"}}
        self.assertIsNotNone(googlecal.parse_event(dict(base), cal))
        accepted = dict(base, attendees=[{"self": True, "responseStatus": "accepted"}])
        self.assertIsNotNone(googlecal.parse_event(accepted, cal))
        declined = dict(base, attendees=[{"self": True, "responseStatus": "declined"}])
        self.assertIsNone(googlecal.parse_event(declined, cal))
        other_declined = dict(base, attendees=[{"email": "x@y", "responseStatus": "declined"}])
        self.assertIsNotNone(googlecal.parse_event(other_declined, cal))
        office = dict(base, eventType="workingLocation")
        self.assertIsNone(googlecal.parse_event(office, cal))

    def test_reconnect_drops_the_previous_accounts_calendar_list(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        google = GoogleCal(None, os.path.join(folder.name, "c.json"), os.path.join(folder.name, "t.bin"),
                           bundled_file=None)
        google._calendars = ("old",)
        google._calendars_at = time.monotonic()
        google.remember("new-refresh")
        self.assertIsNone(google._calendars)

    def test_a_deleted_or_rotated_client_asks_to_reconnect(self):
        for error in ("invalid_grant", "invalid_client", "unauthorized_client"):
            response = mock.Mock()
            response.json = lambda e=error: {"error": e}
            self.assertEqual(googlecal._oauth_error(response), error)
        response = mock.Mock()
        response.json = lambda: {"error": "temporarily_unavailable"}
        self.assertIsNone(googlecal._oauth_error(response))

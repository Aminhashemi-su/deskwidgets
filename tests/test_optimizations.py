"""Tests for resource optimizations, native WinHTTP, direct WAM auth, and menu/sprite hygiene."""

import inspect
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
import unittest
from datetime import date, datetime
from unittest import mock

import pymsalruntime

from deskwidgets import auth, sprites, theme, winapi, winhttp
from deskwidgets.app import App
from deskwidgets.cards.calendar_card import CalendarCard
from deskwidgets.cards.todo_card import TodoCard
from deskwidgets.graph import Graph
from deskwidgets.model import CalendarInfo, Event, Task, TaskList
from deskwidgets.worker import Worker


class ImportDietTests(unittest.TestCase):
    def test_app_import_graph_excludes_heavy_libraries(self):
        code = (
            "import sys; "
            "import deskwidgets.app, deskwidgets.auth, deskwidgets.graph, "
            "deskwidgets.googlecal, deskwidgets.worker, deskwidgets.model, "
            "deskwidgets.sprites, deskwidgets.winhttp; "
            "forbidden = ("
            "'requests', 'urllib3', 'charset_normalizer', 'certifi', 'msal', "
            "'jwt', 'cryptography', 'concurrent.futures', 'logging', "
            "'dataclasses', 'google_auth_oauthlib'"
            "); "
            "leaked = [m for m in forbidden if m in sys.modules]; "
            "assert not leaked, f'unexpectedly imported: {leaked}'"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)


class WinHttpTests(unittest.TestCase):
    def test_url_parsing_enforces_https_and_rejects_credentials_and_injection(self):
        self.assertEqual(
            winhttp._parse_https_url(
                "https://graph.microsoft.com/v1.0/me/calendars?a=1", {"b": "2"}
            ),
            ("graph.microsoft.com", 443, "/v1.0/me/calendars?a=1&b=2"),
        )
        for bad in (
            "",
            "http://graph.microsoft.com/v1.0/me",
            "https://user:pass@graph.microsoft.com/v1.0/me",
            "https://graph.microsoft.com:99999/v1.0/me",
            "https://graph.microsoft.com/v1.0/me\r\nX-Evil: 1",
            "https://graph.microsoft.com/v1.0/me\x00",
            "ftp://graph.microsoft.com/v1.0/me",
        ):
            with self.assertRaises(winhttp.HttpError, msg=bad):
                winhttp._parse_https_url(bad, None)

    def test_header_and_payload_encoding_blocks_crlf_and_bad_names(self):
        headers, body = winhttp._encode_payload(
            {"Authorization": "Bearer abc"}, None, {"title": "Buy milk"}
        )
        self.assertIn(("Authorization", "Bearer abc"), headers)
        self.assertIn(("Content-Type", "application/json; charset=utf-8"), headers)
        self.assertEqual(body, b'{"title":"Buy milk"}')

        headers2, body2 = winhttp._encode_payload(None, {"grant_type": "refresh_token"}, None)
        self.assertIn(("Content-Type", "application/x-www-form-urlencoded"), headers2)
        self.assertEqual(body2, b"grant_type=refresh_token")

        for bad_headers in (
            {"Bad\r\nName": "x"},
            {"Bad:Name": "x"},
            {"Bad Name": "x"},
            {"X-Test": "val\r\nInjected: 1"},
            {"X-Test": "val\x00"},
            {"X-Test": "non-ascii-\u00e9"},
        ):
            with self.assertRaises(winhttp.HttpError):
                winhttp._encode_payload(bad_headers, None, None)

    def test_session_close_defers_handle_teardown_while_request_in_flight(self):
        closed = []
        sess = winhttp.Session()
        sess._session = 100
        sess._connections[("graph.microsoft.com", 443)] = 200
        with mock.patch.object(winhttp._winhttp, "WinHttpCloseHandle", side_effect=closed.append):
            conn = sess._acquire_connection("graph.microsoft.com", 443)
            self.assertEqual(conn, 200)
            sess.close()
            # Must NOT close handles while request is still in flight.
            self.assertEqual(closed, [])
            with self.assertRaises(winhttp.HttpError):
                sess._acquire_connection("graph.microsoft.com", 443)
            sess._release_connection()
            self.assertEqual(closed, [200, 100])

    def test_headers_case_insensitive_and_response_json(self):
        raw = "HTTP/1.1 200 OK\r\nRetry-After: 45\r\nRequest-Id: abc-123\r\n\r\n"
        parsed = winhttp._parse_raw_headers(raw)
        self.assertEqual(parsed.get("retry-after"), "45")
        self.assertEqual(parsed.get("REQUEST-ID"), "abc-123")
        self.assertIsNone(parsed.get("missing"))

        resp = winhttp.Response(200, parsed, b'{"ok":true}')
        self.assertEqual(resp.json(), {"ok": True})
        with self.assertRaises(ValueError):
            winhttp.Response(200, parsed, b"\xff\xfe").json()
        with self.assertRaises(ValueError):
            winhttp.Response(200, parsed, b"not-json").json()

    def test_no_tls_verification_bypass_exists_in_winhttp(self):
        source = inspect.getsource(winhttp)
        self.assertNotIn("SECURITY_FLAG_IGNORE", source)
        self.assertIn("WINHTTP_FLAG_SECURE", source)
        self.assertIn("WINHTTP_DISABLE_REDIRECTS", source)
        self.assertTrue(issubclass(winhttp.HttpError, OSError))


class DirectAuthTests(unittest.TestCase):
    def test_init_makes_no_network_or_broker_calls(self):
        with (
            mock.patch.object(pymsalruntime, "signin_silently", side_effect=AssertionError("called")),
            mock.patch.object(pymsalruntime, "signin_interactively", side_effect=AssertionError("called")),
        ):
            client = auth.Auth()
        self.assertIsNone(client.account_name())
        self.assertIsNone(client.silent_token())

    def test_startup_cache_force_refresh_and_sign_out(self):
        fake_account = _FakeAccount("acc-1", "  user@outlook.com  ")
        first_result = _FakeResult(token="tok-1", expiry=int(time.time()) + 3600, account=fake_account)
        refreshed = _FakeResult(token="tok-2", expiry=int(time.time()) + 3600, account=fake_account)
        signed_out = []

        def fake_signin_silently(_params, _cid, cb):
            cb(first_result)

        def fake_read_account(account_id, _cid, cb):
            self.assertEqual(account_id, "acc-1")
            cb(_FakeReadResult(fake_account))

        def fake_acquire_silently(_params, _cid, account, cb):
            self.assertIs(account, fake_account)
            cb(refreshed)

        def fake_signout(client_id, _cid, account, cb):
            signed_out.append((client_id, account.get_account_id()))
            cb(_FakeSignOutResult())

        with (
            mock.patch.object(pymsalruntime, "set_is_pii_enabled") as pii_mock,
            mock.patch.object(pymsalruntime, "signin_silently", side_effect=fake_signin_silently),
            mock.patch.object(pymsalruntime, "read_account_by_id", side_effect=fake_read_account),
            mock.patch.object(
                pymsalruntime, "acquire_token_silently", side_effect=fake_acquire_silently
            ) as acquire_mock,
            mock.patch.object(pymsalruntime, "signout_silently", side_effect=fake_signout),
        ):
            client = auth.Auth()
            self.assertEqual(client.startup_token(12345), "tok-1")
            pii_mock.assert_called_once_with(0)
            self.assertEqual(client.account_name(), "user@outlook.com")

            # Valid cached token avoids broker IPC.
            self.assertEqual(client.silent_token(), "tok-1")
            self.assertEqual(acquire_mock.call_count, 0)

            # Force refresh (on 401) passes stale token via _auth_params(renew_token=...).
            with mock.patch.object(
                auth,
                "_auth_params",
                wraps=auth._auth_params,
            ) as params_spy:
                self.assertEqual(client.silent_token(force_refresh=True), "tok-2")
                self.assertEqual(acquire_mock.call_count, 1)
                params_spy.assert_called_once_with(renew_token="tok-1")

            client.sign_out()
            self.assertEqual(len(signed_out), 1)
            self.assertIsNone(client.account_name())
            self.assertIsNone(client.silent_token())

    def test_interactive_falls_back_only_on_recoverable_broker_status(self):
        fake_account = _FakeAccount("acc-2", "me@outlook.com")
        err_interact = _FakeError(pymsalruntime.Response_Status.Status_InteractionRequired)
        err_offline = _FakeError(pymsalruntime.Response_Status.Status_NoNetwork)
        ok_result = _FakeResult(token="tok-ui", expiry=int(time.time()) + 3600, account=fake_account)

        with (
            mock.patch.object(pymsalruntime, "set_is_pii_enabled"),
            mock.patch.object(
                pymsalruntime,
                "signin_silently",
                side_effect=lambda _p, _c, cb: cb(_FakeResult(error=err_offline)),
            ),
            mock.patch.object(
                pymsalruntime,
                "signin_interactively",
                side_effect=AssertionError("should not open picker offline"),
            ),
        ):
            self.assertIsNone(auth.Auth().interactive_token(99))

        with (
            mock.patch.object(pymsalruntime, "set_is_pii_enabled"),
            mock.patch.object(
                pymsalruntime,
                "signin_silently",
                side_effect=lambda _p, _c, cb: cb(_FakeResult(error=err_interact)),
            ),
            mock.patch.object(
                pymsalruntime,
                "signin_interactively",
                side_effect=lambda hwnd, _p, _c, _h, cb: cb(ok_result),
            ),
        ):
            self.assertEqual(auth.Auth().interactive_token(99), "tok-ui")

    def test_correlation_id_is_valid_uuid4(self):
        cid = auth._correlation_id()
        self.assertRegex(
            cid,
            r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$",
        )

    def test_force_refresh_clears_revoked_cache_and_signout_drops_stale_result(self):
        fake_account = _FakeAccount("acc-3", "user@outlook.com")
        ok_res = _FakeResult(token="revoked-tok", expiry=int(time.time()) + 3600, account=fake_account)
        err_res = _FakeResult(error=_FakeError(pymsalruntime.Response_Status.Status_InteractionRequired))

        with (
            mock.patch.object(pymsalruntime, "set_is_pii_enabled"),
            mock.patch.object(pymsalruntime, "signin_silently", side_effect=lambda _p, _c, cb: cb(ok_res)),
            mock.patch.object(pymsalruntime, "read_account_by_id", side_effect=lambda _a, _c, cb: cb(_FakeReadResult(fake_account))),
            mock.patch.object(pymsalruntime, "acquire_token_silently", side_effect=lambda _p, _c, _a, cb: cb(err_res)),
            # Without this, sign_out() calls the real broker with a fake account,
            # which raises TypeError and writes it to the user's real log.
            mock.patch.object(pymsalruntime, "signout_silently", side_effect=lambda _id, _c, _a, cb: cb(err_res)) as signout,
            mock.patch.object(auth.log, "record") as record,
        ):
            client = auth.Auth()
            self.assertEqual(client.startup_token(0), "revoked-tok")
            # Failed force_refresh must evict the revoked cached token.
            self.assertIsNone(client.silent_token(force_refresh=True))
            self.assertIsNone(client._access_token)

            # A stale broker result from before sign_out() must be ignored.
            old_gen = client._gen
            client.sign_out()
            self.assertIsNone(client._accept(ok_res, old_gen))
            self.assertIsNone(client._access_token)
            signout.assert_called_once()
            record.assert_not_called()


class CornerSpriteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tk.Tk()
        cls.root.withdraw()

    @classmethod
    def tearDownClass(cls):
        sprites.clear_cache()
        cls.root.destroy()

    def test_four_corners_match_full_rounded_rect_pixel_for_pixel(self):
        for mode, fill in (("dark", "#2A3F55"), ("light", "#E8F0FA")):
            theme.apply(mode)
            for radius in (6, 10, 12, 16):
                width, height = radius * 4 + 7, radius * 2 + 5
                full = sprites.rounded_rect(width, height, radius, fill, theme.CARD)
                tl, tr, bl, br = sprites.corners(radius, fill, theme.CARD)
                for y in range(radius):
                    for x in range(radius):
                        self.assertEqual(_px(tl, x, y), _px(full, x, y))
                        self.assertEqual(_px(tr, x, y), _px(full, width - radius + x, y))
                        self.assertEqual(_px(bl, x, y), _px(full, x, height - radius + y))
                        self.assertEqual(
                            _px(br, x, y), _px(full, width - radius + x, height - radius + y)
                        )
        sprites.clear_cache()
        self.assertEqual(len(sprites._cache), 0)
        theme.apply("light")


class CardHygieneTests(unittest.TestCase):
    def setUp(self):
        sprites.clear_cache()
        self.root = tk.Tk()
        self.root.withdraw()
        theme.apply("dark")

    def tearDown(self):
        with winapi._cards_lock:
            winapi._cards.clear()
        sprites.clear_cache()
        self.root.destroy()
        theme.apply("light")

    def test_shared_fonts_no_menu_leak_and_noop_redraw_skip(self):
        fonts = theme.Fonts(self.root, 1.0)
        noop = lambda *args, **kwargs: None
        cal = CalendarCard(
            self.root, (320, 300), (0, 0), 1.0, noop, noop, noop, noop, noop, noop, noop,
            shown=False, fonts=fonts,
        )
        todo = TodoCard(
            self.root, (320, 260), (0, 320), 1.0, noop, noop, noop, noop, noop, noop, noop, noop, noop,
            shown=False, fonts=fonts,
        )
        self.assertIs(cal.fonts, fonts)
        self.assertIs(todo.fonts, fonts)

        cals = [CalendarInfo("c1", "Work", "#378ADD")]
        ev = [Event("c1", "#378ADD", "Standup", False, datetime(2026, 11, 24, 9, 0).astimezone(),
                    datetime(2026, 11, 24, 9, 30).astimezone(), date(2026, 11, 24), date(2026, 11, 24))]
        lists = [TaskList("l1", "Tasks", True)]
        tasks = [Task("t1", "Ship", None)]

        cal.show_data(cals, ev, datetime.now().astimezone(), False, "upnext", set())
        todo.show_tasks(lists, tasks, "l1")
        cal_children = len(cal.children)
        todo_children = len(todo.children)

        # Repeated identical refreshes neither leak menus nor redraw.
        with (
            mock.patch.object(cal, "redraw", side_effect=AssertionError("redundant cal redraw")),
            mock.patch.object(todo, "redraw", side_effect=AssertionError("redundant todo redraw")),
        ):
            for _ in range(15):
                cal.show_data(cals, ev, datetime.now().astimezone(), False, "upnext", set())
                todo.show_tasks(lists, tasks, "l1")

        # Repeated explicit menu rebuilds also destroy old menus (bounded children count).
        for _ in range(20):
            cal.refresh_menu()
            todo.refresh_menu()
        self.assertEqual(len(cal.children), cal_children)
        self.assertEqual(len(todo.children), todo_children)

        # Switching to another empty month still redraws (never skipped by unchanged).
        cal.show_data(cals, [], datetime.now().astimezone(), False, "month", set())
        cal.note_month(2026, 12, date(2026, 12, 1))
        redraws = 0
        orig_redraw = cal.redraw
        def count_redraw():
            nonlocal redraws
            redraws += 1
            orig_redraw()
        with mock.patch.object(cal, "redraw", side_effect=count_redraw):
            cal.show_data(cals, [], datetime.now().astimezone(), False, "month", set())
        self.assertEqual(redraws, 1)

        # Midnight rollover flips "Tomorrow · 14:00" (blue) -> "Today · 14:00" (red) with identical Tasks.
        remind = datetime(2026, 11, 24, 14, 0).astimezone()
        timed = [Task("t2", "Call", date(2026, 11, 24), False, remind)]
        with mock.patch("deskwidgets.cards.todo_card._now", return_value=datetime(2026, 11, 23, 23, 55).astimezone()):
            todo.show_tasks(lists, timed, "l1")
        todo_redraws = 0
        orig_todo = todo.redraw
        def count_todo():
            nonlocal todo_redraws
            todo_redraws += 1
            orig_todo()
        with (
            mock.patch("deskwidgets.cards.todo_card._now", return_value=datetime(2026, 11, 24, 0, 5).astimezone()),
            mock.patch.object(todo, "redraw", side_effect=count_todo),
        ):
            todo.show_tasks(lists, timed, "l1")
        self.assertEqual(todo_redraws, 1)

        cal.destroy()
        todo.destroy()


class CacheAndSchedulingTests(unittest.TestCase):
    def test_todo_list_cache_reuses_and_recovers_on_404(self):
        graph = Graph()
        list_calls = 0
        task_statuses = [200, 200, 404, 200]

        def fake_values(_token, url, _params):
            nonlocal list_calls
            if url.endswith("/me/todo/lists"):
                list_calls += 1
                return [{"id": f"L{list_calls}", "displayName": "Tasks", "wellknownListName": "defaultList"}], 200
            status = task_statuses.pop(0)
            if status != 200:
                return None, status
            return [{"id": "t1", "title": "One", "status": "notStarted"}], 200

        graph._values = fake_values
        res1, st1 = graph.load_tasks("tok", None, reuse_list=True)
        res2, st2 = graph.load_tasks("tok", "L1", reuse_list=True)
        self.assertEqual((st1, st2, list_calls), (200, 200, 1))
        self.assertEqual(res1.list_id, "L1")
        self.assertEqual(res2.list_id, "L1")

        # 404 on cached list invalidates cache and re-fetches /me/todo/lists once.
        res3, st3 = graph.load_tasks("tok", "L1", reuse_list=True)
        self.assertEqual((st3, list_calls), (200, 2))
        self.assertEqual(res3.list_id, "L2")

    def test_hidden_card_skips_timed_refresh_and_hide_calendar_is_local_only(self):
        app = App.__new__(App)
        app._exiting = False
        app._signed_in = True
        app._calendar_shown = False
        app._todo_shown = False
        app._hidden = set()
        app._cal_cache = {}
        armed = []
        loaded = []
        app._arm = lambda which, sec: armed.append((which, sec))
        app._load = lambda *args, **kwargs: loaded.append((args, kwargs))
        app._save = lambda: None
        app._calendar = mock.Mock(hwnd=1)
        app._todo = mock.Mock(hwnd=2)

        app._timed("calendar")
        app._timed("tasks")
        self.assertEqual(loaded, [])
        self.assertEqual([w for w, _s in armed], ["calendar", "tasks"])

        app._toggle("cal-1", False)
        self.assertEqual(loaded, [])
        app._toggle("cal-1", True)
        self.assertEqual(len(loaded), 1)


class ModelAndWorkerTests(unittest.TestCase):
    def test_models_are_frozen_slotted_and_hashable(self):
        ev = Event("c1", "#378ADD", "Hi", True, None, None, date(2026, 11, 24), date(2026, 11, 24))
        self.assertFalse(hasattr(ev, "__dict__"))
        self.assertEqual(ev.link, "")
        self.assertEqual(ev.location, "")
        with self.assertRaises(AttributeError):
            ev.subject = "Changed"
        self.assertEqual(hash(ev), hash(Event("c1", "#378ADD", "Hi", True, None, None, date(2026, 11, 24), date(2026, 11, 24))))

        task = Task("t1", "Read", None)
        self.assertFalse(hasattr(task, "__dict__"))
        with self.assertRaises(AttributeError):
            task.title = "Nope"

    def test_worker_runs_fifo_and_isolates_errors(self):
        done_event = threading.Event()
        seen = []

        def schedule(_ms, fn):
            fn()

        worker = Worker(schedule)
        with tempfile.TemporaryDirectory() as folder, mock.patch(
            "deskwidgets.log.path", return_value=os.path.join(folder, "log.txt")
        ):
            worker.submit(lambda: 1, lambda v, e: seen.append((v, e)))
            worker.submit(lambda: (_ for _ in ()).throw(ValueError("boom")), lambda v, e: seen.append((v, e)))
            worker.submit(lambda: 3, lambda v, e: (seen.append((v, e)), done_event.set()))
            self.assertTrue(done_event.wait(5))
            worker.shutdown()
        self.assertEqual(seen, [(1, None), (None, "ValueError"), (3, None)])

    def test_winapi_eco_qos_and_trim_working_set(self):
        self.assertIsInstance(winapi.set_thread_eco_qos(), bool)
        self.assertIsInstance(winapi.trim_working_set(), bool)


def _px(image, x, y):
    value = image.get(x, y)
    if isinstance(value, str):
        return tuple(int(part) for part in value.split())
    return tuple(int(part) for part in value)


class _FakeAccount:
    def __init__(self, account_id, username):
        self._id = account_id
        self._username = username

    def get_account_id(self):
        return self._id

    def get_user_name(self):
        return self._username


class _FakeError:
    def __init__(self, status):
        self._status = status

    def get_status(self):
        return self._status


class _FakeResult:
    def __init__(self, token="", expiry=0, account=None, error=None):
        self._token = token
        self._expiry = expiry
        self._account = account
        self._error = error

    def get_error(self):
        return self._error

    def get_access_token(self):
        return self._token

    def get_access_token_expiry_time(self):
        return self._expiry

    def get_account(self):
        return self._account

    def get_id_token(self):
        return ""


class _FakeReadResult:
    def __init__(self, account):
        self._account = account

    def get_error(self):
        return None

    def get_account(self):
        return self._account


class _FakeSignOutResult:
    def get_error(self):
        return None

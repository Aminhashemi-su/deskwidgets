"""Refresh delays. No Tk and no network."""

import unittest
from unittest.mock import patch

from deskwidgets import config
from deskwidgets.app import App
from deskwidgets.schedule import focus_due, next_delay


class ScheduleTests(unittest.TestCase):
    def test_success_uses_the_normal_interval(self):
        self.assertEqual(next_delay(True, 3, 200, None, 600), (600, 0))

    def test_other_errors_climb_and_then_stay_at_ten_minutes(self):
        self.assertEqual(next_delay(False, 0, 0, None, 600), (60, 1))
        self.assertEqual(next_delay(False, 1, 500, None, 600), (120, 2))
        self.assertEqual(next_delay(False, 2, 0, None, 600), (300, 3))
        self.assertEqual(next_delay(False, 3, 0, None, 600), (600, 4))
        self.assertEqual(next_delay(False, 4, 0, None, 600), (600, 5))

    def test_throttle_waits_for_retry_after_and_caps_at_five_minutes(self):
        self.assertEqual(next_delay(False, 2, 429, 30, 600), (30, 2))
        self.assertEqual(next_delay(False, 2, 503, 9999, 600), (300, 2))
        # Without Retry-After, throttling backs off instead of retrying every second.
        self.assertEqual(next_delay(False, 0, 504, None, 600), (60, 1))
        self.assertEqual(next_delay(False, 1, 429, None, 600), (120, 2))

    def test_focus_after_sixty_seconds(self):
        self.assertTrue(focus_due(None, 100, 60))
        self.assertFalse(focus_due(50, 100, 60))
        self.assertTrue(focus_due(40, 100, 60))


class LockedSessionTests(unittest.TestCase):
    def _make_app(self):
        app = App.__new__(App)
        app._exiting = False
        app._signed_in = True
        app._ready = True
        app._edits = 0
        app._cal_at = None
        app._task_at = None
        app._calendar = _DummyCard(101)
        app._todo = _DummyCard(202)
        app._armed = []
        app._loads = []
        app._arm = lambda which, sec: app._armed.append((which, sec))
        app._load = lambda *args, **kwargs: app._loads.append((args, kwargs))
        return app

    def test_locked_session_skips_timed_and_focus_refreshes_and_unlock_resumes(self):
        app = self._make_app()
        event = type("E", (), {"widget": app._calendar})()
        with patch("deskwidgets.app.winapi.session_locked", return_value=True):
            app._timed("calendar")
            app._timed("tasks")
            app._on_focus("calendar", event)
        self.assertEqual(app._loads, [])
        self.assertEqual(
            app._armed,
            [
                ("calendar", config.CALENDAR_REFRESH_SEC),
                ("tasks", config.TASK_REFRESH_SEC),
            ],
        )
        with patch("deskwidgets.app.winapi.session_locked", return_value=False):
            app._timed("calendar")
            app._on_focus("calendar", event)
        self.assertEqual(len(app._loads), 2)


class _DummyCard:
    def __init__(self, hwnd):
        self.hwnd = hwnd
        self.canvas = object()
        self.entry = object()

    def has_pending_edit(self):
        return False

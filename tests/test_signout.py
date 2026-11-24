"""Sign-out drops a load that has not finished. No window and no network."""

import unittest
from datetime import date

from deskwidgets.app import App
from deskwidgets.model import month_fetch_bounds_naive


class SignOutTests(unittest.TestCase):
    def test_an_in_flight_load_is_stale_after_sign_out(self):
        app = App.__new__(App)
        app._cal_gen = 2
        app._task_gen = 5
        app._cal_busy = True
        app._task_busy = True
        app._have = True
        app._tasks_ok = True
        app._signed_in = True
        app._cancel_refresh = lambda: None
        app._calendar = _Card()
        app._todo = _Card()
        app._show_signed_out()
        current_cal, current_task = app._load_current(True, 2, True, 5)
        self.assertFalse(current_cal or current_task)
        self.assertEqual((app._cal_gen, app._task_gen), (3, 6))
        self.assertFalse(app._signed_in)
        self.assertFalse(app._cal_busy)
        self.assertFalse(app._task_busy)
        self.assertFalse(app._have)
        self.assertFalse(app._tasks_ok)
        self.assertEqual(app._calendar.session, (False, None))
        self.assertEqual(app._todo.session, (False, None))
        self.assertEqual(app._calendar.drawn, 1)
        self.assertEqual(app._todo.drawn, 1)
        fresh_cal, fresh_task = app._load_current(True, app._cal_gen, False, 5)
        self.assertTrue(fresh_cal)
        self.assertFalse(fresh_task)

    def test_switch_layout_is_instant_when_loaded_range_covers_both_views(self):
        app = App.__new__(App)
        today = date.today()
        app._layout = "upnext"
        app._month = today.replace(day=1)
        app._have = True
        app._cal_range = month_fetch_bounds_naive(today.year, today.month, today)
        app._save = lambda: None
        loads = []
        app._load = lambda *args, **kwargs: loads.append((args, kwargs))
        app._calendar = _Card()

        app._switch_layout()
        self.assertEqual(app._layout, "month")
        self.assertEqual(loads, [])
        self.assertEqual(app._calendar.redraws, 1)

        app._switch_layout()
        self.assertEqual(app._layout, "upnext")
        self.assertEqual(loads, [])
        self.assertEqual(app._calendar.redraws, 2)

    def test_month_cache_restores_visited_month_with_zero_network_calls(self):
        app = App.__new__(App)
        today = date.today()
        app._layout = "month"
        app._month = today.replace(day=1)
        app._have = True
        app._cal_gen = 1
        app._cal_busy = False
        app._hidden = set()
        app._cal_range = None
        app._cal_cache = {}
        app._outlook = None
        app._google_view = None
        app._updated = None
        app._calendar = _Card()
        shown = []
        app._show_calendar = lambda kind, view, clear=False: shown.append((kind, view, clear))

        nov_bounds = month_fetch_bounds_naive(today.year, today.month, today)
        from deskwidgets.graph import CalendarLoad
        fake_outlook = CalendarLoad([], [], ())
        app._remember_range(nov_bounds, fake_outlook, None)

        self.assertTrue(app._restore_cached(*nov_bounds))
        self.assertEqual(len(shown), 1)
        self.assertIs(app._outlook, fake_outlook)


class _Card:
    def __init__(self):
        self.session = None
        self.drawn = 0
        self.redraws = 0
        self.hwnd = 0

    def set_session(self, signed_in, name):
        self.session = (signed_in, name)

    def show_signed_out(self):
        self.drawn += 1

    def note_layout(self, _layout):
        pass

    def note_month(self, _year, _month, _selected):
        pass

    def redraw(self):
        self.redraws += 1

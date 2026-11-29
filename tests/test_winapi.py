"""Window style, glass opacity, card titles, and AppUserModelID tests."""

import ctypes
import tkinter as tk
import unittest
from ctypes import wintypes
from unittest.mock import patch

from deskwidgets import sprites, theme, winapi
from deskwidgets.cards.base import Card
from deskwidgets.cards.calendar_card import CalendarCard
from deskwidgets.cards.todo_card import TodoCard
from deskwidgets.model import Task, TaskList

user32 = ctypes.WinDLL("user32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
ole32 = ctypes.WinDLL("ole32", use_last_error=True)

user32.GetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int]
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.GetLayeredWindowAttributes.argtypes = [
    ctypes.c_void_p,
    ctypes.POINTER(wintypes.COLORREF),
    ctypes.POINTER(ctypes.c_ubyte),
    ctypes.POINTER(wintypes.DWORD),
]
user32.GetLayeredWindowAttributes.restype = ctypes.c_bool
user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
user32.IsWindowVisible.restype = ctypes.c_bool
shell32.GetCurrentProcessExplicitAppUserModelID.argtypes = [ctypes.POINTER(wintypes.LPWSTR)]
shell32.GetCurrentProcessExplicitAppUserModelID.restype = ctypes.c_long
ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
ole32.CoTaskMemFree.restype = None


def _exstyle(hwnd):
    return user32.GetWindowLongPtrW(ctypes.c_void_p(int(hwnd)), winapi.GWL_EXSTYLE) & 0xFFFFFFFF


def _alpha(hwnd):
    level = ctypes.c_ubyte(0)
    flags = wintypes.DWORD(0)
    ok = user32.GetLayeredWindowAttributes(
        ctypes.c_void_p(int(hwnd)), None, ctypes.byref(level), ctypes.byref(flags)
    )
    return int(level.value) if ok else None


class ExStyleTests(unittest.TestCase):
    def test_card_exstyle_always_sets_toolwindow_and_clears_appwindow(self):
        base = winapi.WS_EX_APPWINDOW
        self.assertEqual(winapi.card_exstyle(base), winapi.WS_EX_TOOLWINDOW)
        self.assertEqual(
            winapi.card_exstyle(base, layered=True),
            winapi.WS_EX_TOOLWINDOW | winapi.WS_EX_LAYERED,
        )
        self.assertEqual(
            winapi.card_exstyle(winapi.WS_EX_LAYERED | winapi.WS_EX_APPWINDOW, layered=False),
            winapi.WS_EX_TOOLWINDOW,
        )

    def test_app_user_model_id_sets_process_identity(self):
        hr = winapi.set_app_user_model_id()
        self.assertEqual(hr, 0)
        out = wintypes.LPWSTR()
        self.assertEqual(shell32.GetCurrentProcessExplicitAppUserModelID(ctypes.byref(out)), 0)
        try:
            self.assertEqual(out.value, winapi.APP_USER_MODEL_ID)
        finally:
            ole32.CoTaskMemFree(out)


class CardWindowTests(unittest.TestCase):
    def setUp(self):
        sprites._cache.clear()
        self.root = tk.Tk()
        self.root.withdraw()
        theme.apply("dark")

    def tearDown(self):
        with winapi._cards_lock:
            winapi._cards.clear()
        sprites._cache.clear()
        try:
            self.root.destroy()
        except tk.TclError:
            pass
        theme.apply("light")

    def _assert_tool_window(self, hwnd):
        ex = _exstyle(hwnd)
        self.assertTrue(ex & winapi.WS_EX_TOOLWINDOW, f"missing WS_EX_TOOLWINDOW: {ex:#x}")
        self.assertFalse(ex & winapi.WS_EX_APPWINDOW, f"unexpected WS_EX_APPWINDOW: {ex:#x}")
        return ex

    def test_tool_window_style_survives_glass_hide_show_theme_and_release(self):
        card = Card(
            self.root,
            (200, 200),
            (50, 50),
            on_exit=lambda: None,
            scale=1.0,
            layer=0,
            title="DeskWidgets Calendar",
            shown=True,
            glass=True,
        )
        self.root.update()
        self.assertEqual(card.title(), "DeskWidgets Calendar")
        ex = self._assert_tool_window(card.hwnd)
        self.assertTrue(ex & winapi.WS_EX_LAYERED)
        self.assertEqual(_alpha(card.hwnd), round(theme.GLASS_ALPHA * 255))

        # Glass off -> solid, still a tool window.
        card.set_glass(False)
        self.root.update()
        ex = self._assert_tool_window(card.hwnd)
        self.assertFalse(ex & winapi.WS_EX_LAYERED)

        # Glass back on -> layered again, still a tool window.
        card.set_glass(True)
        self.root.update()
        ex = self._assert_tool_window(card.hwnd)
        self.assertTrue(ex & winapi.WS_EX_LAYERED)
        self.assertEqual(_alpha(card.hwnd), round(theme.GLASS_ALPHA * 255))

        # Tray hide / show cycle.
        card.withdraw()
        self.root.update()
        card.show_on_screen((50, 50), (200, 200))
        self.root.update()
        ex = self._assert_tool_window(card.hwnd)
        self.assertTrue(ex & winapi.WS_EX_LAYERED)
        self.assertEqual(_alpha(card.hwnd), round(theme.GLASS_ALPHA * 255))

        # Light / dark theme switch.
        theme.apply("light")
        card.apply_theme()
        self.root.update()
        self._assert_tool_window(card.hwnd)
        theme.apply("dark")
        card.apply_theme()
        self.root.update()
        self._assert_tool_window(card.hwnd)

        # Win+D release path restores WS_EX_TOOLWINDOW if it was ever stripped.
        stripped = (_exstyle(card.hwnd) & ~winapi.WS_EX_TOOLWINDOW) | winapi.WS_EX_APPWINDOW
        user32.SetWindowLongPtrW(ctypes.c_void_p(card.hwnd), winapi.GWL_EXSTYLE, stripped)
        winapi._let_go(card.hwnd)
        self.root.update()
        self._assert_tool_window(card.hwnd)
        self.assertTrue(user32.IsWindowVisible(ctypes.c_void_p(card.hwnd)))

    def test_calendar_and_todo_cards_have_real_titles(self):
        cal = CalendarCard(
            self.root,
            (200, 200),
            (50, 50),
            1.0,
            on_exit=lambda: None,
            on_sign_in=lambda _card: None,
            on_prev=lambda: None,
            on_next=lambda: None,
            on_switch=lambda: None,
            on_toggle=lambda _cid, _shown: None,
            on_retry=lambda: None,
            shown=False,
            glass=True,
        )
        todo = TodoCard(
            self.root,
            (200, 200),
            (50, 280),
            1.0,
            on_exit=lambda: None,
            on_sign_in=lambda _card: None,
            on_retry=lambda: None,
            on_pick=lambda _lid: None,
            on_add=lambda _tid, _title: None,
            on_rename=lambda _tid, _title, _prev: None,
            on_complete=lambda _tid, _done: None,
            on_remove=lambda _task, _idx: None,
            on_hide=lambda: None,
            shown=False,
            glass=True,
        )
        self.assertEqual(cal.title(), "DeskWidgets Calendar")
        self.assertEqual(todo.title(), "DeskWidgets To Do")
        self._assert_tool_window(cal.hwnd)
        self._assert_tool_window(todo.hwnd)
        self.assertFalse(user32.IsWindowVisible(ctypes.c_void_p(cal.hwnd)))
        self.assertFalse(user32.IsWindowVisible(ctypes.c_void_p(todo.hwnd)))

    def test_todo_card_entry_accepts_typing_add_rename_and_escape(self):
        added = []
        renamed = []
        todo = TodoCard(
            self.root,
            (320, 300),
            (50, 50),
            1.0,
            on_exit=lambda: None,
            on_sign_in=lambda _card: None,
            on_retry=lambda: None,
            on_pick=lambda _lid: None,
            on_add=lambda tid, title: added.append((tid, title)),
            on_rename=lambda tid, title, prev: renamed.append((tid, title, prev)),
            on_complete=lambda _tid, _done: None,
            on_remove=lambda _task, _idx: None,
            on_hide=lambda: None,
            shown=True,
            glass=True,
        )
        task = Task("t1", "Original", None)
        todo.show_tasks([TaskList("l1", "Tasks", True)], [task], "l1")
        self.root.update()

        todo._begin_add()
        self.root.update()
        todo.entry.insert(0, "New task")
        todo.entry.event_generate("<Return>")
        self.root.update()
        self.assertEqual(added, [("local-1", "New task")])

        todo._cancel_entry()
        todo._begin_rename(task)
        self.root.update()
        todo.entry.delete(0, "end")
        todo.entry.insert(0, "Renamed task")
        todo.entry.event_generate("<Return>")
        self.root.update()
        self.assertEqual(renamed, [("t1", "Renamed task", "Original")])

        todo._begin_rename(todo._task("t1"))
        self.root.update()
        todo.entry.delete(0, "end")
        todo.entry.insert(0, "Discarded")
        todo.entry.event_generate("<Escape>")
        self.root.update()
        self.assertEqual(todo._task("t1").title, "Renamed task")
        self._assert_tool_window(todo.hwnd)

    def test_move_survives_a_z_order_change_before_tk_goes_idle(self):
        """Regression: stacked To Do stayed under the grown calendar on first launch."""
        card = Card(
            self.root,
            (200, 120),
            (40, 40),
            on_exit=lambda: None,
            scale=1.0,
            layer=0,
            title="DeskWidgets To Do",
            shown=True,
        )
        self.root.update()
        card.move_to(40, 300)
        winapi.lift_cards([card.hwnd])  # launch lifts cards topmost before Tk goes idle
        self.root.update()
        rect = wintypes.RECT()
        user32.GetWindowRect(ctypes.c_void_p(card.hwnd), ctypes.byref(rect))
        self.assertEqual((rect.left, rect.top), (40, 300))
        card.nudge(10, 20)
        winapi.restack_desktop()  # while lifted, this re-applies HWND_TOPMOST
        self.root.update()
        user32.GetWindowRect(ctypes.c_void_p(card.hwnd), ctypes.byref(rect))
        self.assertEqual((rect.left, rect.top), (50, 320))
        winapi.settle_cards()


    def test_hidden_card_keeps_its_real_position_when_data_resizes_it(self):
        """Regression: Tk reports a made-up spot for a never-shown card; saves used it."""
        card = Card(
            self.root,
            (200, 120),
            (900, 100),
            on_exit=lambda: None,
            scale=1.0,
            layer=0,
            title="DeskWidgets Calendar",
            shown=False,
        )
        self.root.update()
        self.assertEqual(card.origin(), (900, 100))
        card._resize(300)  # data arrived while hidden
        self.root.update()
        self.assertEqual(card.origin(), (900, 100))
        card.nudge(10, 0)
        self.assertEqual(card.origin(), (910, 100))

    def test_show_on_screen_brings_an_off_screen_card_back(self):
        card = Card(
            self.root,
            (200, 120),
            (-5000, -5000),
            on_exit=lambda: None,
            scale=1.0,
            layer=0,
            title="DeskWidgets To Do",
            shown=True,
        )
        self.root.update()
        card.show_on_screen((-5000, -5000), (200, 120))  # remembered spot is off-screen too
        winapi.lift_cards([card.hwnd], focus=False)
        self.root.update()
        x, y = card.origin()
        self.assertTrue(winapi.on_screen(x, y, 200), (x, y))
        winapi.settle_cards()


class DesktopZOrderTests(unittest.TestCase):
    def tearDown(self):
        winapi._lifted = False
        winapi._cancel_rechecks()
        with winapi._timers_lock:
            for timer in winapi._release_timers.values():
                timer.cancel()
            winapi._release_timers.clear()
        with winapi._cards_lock:
            winapi._cards.clear()

    def test_desktop_foreground_lifts_stuck_card_immediately_and_cancels_on_app_focus(self):
        cal, todo, shell, app = 1001, 1002, 2001, 3001
        winapi.register_card(cal, pinned=False, layer=0)
        winapi.register_card(todo, pinned=False, layer=1)
        owners = []
        z_calls = []
        timers = []

        class _FakeTimer:
            def __init__(self, delay, fn, args=()):
                self.delay = delay
                self.fn = fn
                self.args = args
                self.daemon = False
                self.cancelled = False
                timers.append(self)

            def start(self):
                pass

            def cancel(self):
                self.cancelled = True

        with (
            patch.object(winapi.user32, "GetAncestor", side_effect=lambda h, _f: h),
            patch.object(
                winapi,
                "_class_name",
                side_effect=lambda h: "Progman" if int(h) == shell else "Chrome_WidgetWin_1",
            ),
            patch.object(winapi.user32, "IsWindowVisible", return_value=True),
            patch.object(winapi, "_above", side_effect=lambda c, _s: int(c) == todo),
            patch.object(
                winapi.user32,
                "SetWindowLongPtrW",
                side_effect=lambda h, idx, val: owners.append((int(h.value), idx, int(val))) or 0,
            ),
            patch.object(winapi, "_z", side_effect=lambda h, pos: z_calls.append((int(h), int(pos)))),
            patch.object(winapi, "ensure_tool_window"),
            patch.object(winapi, "restack_desktop"),
            patch.object(winapi.threading, "Timer", _FakeTimer),
        ):
            winapi._on_foreground(0, 0, shell, 0, 0, 0, 0)
            # Calendar was lifted immediately at t=0 (not waiting 0.4 s)
            self.assertIn((cal, winapi.GWLP_HWNDPARENT, shell), owners)
            self.assertNotIn((todo, winapi.GWLP_HWNDPARENT, shell), owners)
            recheck_delays = [t.delay for t in timers if t.fn is winapi._recheck_desktop]
            self.assertEqual(recheck_delays, list(winapi._RECHECK_DELAYS))

            # Focusing an app cancels pending timers and clears owner immediately
            winapi._on_foreground(0, 0, app, 0, 0, 0, 0)
            self.assertTrue(all(t.cancelled for t in timers))
            self.assertIn((cal, winapi.GWLP_HWNDPARENT, 0), owners)

    def test_place_band_recovers_visible_card_stuck_below_shell(self):
        cal, todo, shell, other = 1001, 1002, 2001, 4001
        owners = []
        placed = []
        with (
            patch.object(winapi, "_highest_shell", return_value=shell),
            patch.object(winapi, "_window_above", return_value=other),
            patch.object(winapi, "_place_after", side_effect=lambda h, after: placed.append((int(h), int(after)))),
            patch.object(winapi.user32, "IsWindowVisible", return_value=True),
            patch.object(winapi, "_above", side_effect=lambda c, _s: int(c) == todo),
            patch.object(
                winapi.user32,
                "SetWindowLongPtrW",
                side_effect=lambda h, idx, val: owners.append((int(h.value), idx, int(val))) or 0,
            ),
            patch.object(winapi, "ensure_tool_window"),
        ):
            winapi._place_band([(0, cal), (1, todo)])
        self.assertEqual(
            owners,
            [(cal, winapi.GWLP_HWNDPARENT, shell), (cal, winapi.GWLP_HWNDPARENT, 0)],
        )
        # Re-placed with To Do above Calendar after ownership lift
        self.assertEqual(placed[-2:], [(todo, other), (cal, todo)])

    def test_lifted_cards_stay_topmost_across_restack_until_other_window_focused(self):
        cal, todo, other_app = 1001, 1002, 3001
        winapi.register_card(cal, pinned=False, layer=0)
        winapi.register_card(todo, pinned=False, layer=1)
        z_calls = []
        band_calls = []

        with (
            patch.object(winapi, "_z", side_effect=lambda h, pos: z_calls.append((int(h), int(pos)))),
            patch.object(winapi, "_place_band", side_effect=lambda cards: band_calls.append(list(cards))),
            patch.object(winapi.user32, "SetForegroundWindow", return_value=True),
            patch.object(winapi.user32, "GetForegroundWindow", return_value=todo),
            patch.object(winapi.user32, "GetAncestor", side_effect=lambda h, _f: h),
            patch.object(winapi, "_class_name", return_value="Chrome_WidgetWin_1"),
        ):
            self.assertTrue(winapi.lift_cards([cal, todo], focus=True))
            self.assertTrue(winapi._lifted)
            # Restacking while lifted keeps cards topmost instead of dropping behind apps.
            z_calls.clear()
            winapi.restack_desktop()
            self.assertEqual(z_calls, [(cal, winapi.HWND_TOPMOST), (todo, winapi.HWND_TOPMOST)])
            self.assertEqual(band_calls, [])

            # Focusing one of our own cards keeps _lifted active.
            winapi._on_foreground(0, 0, cal, 0, 0, 0, 0)
            self.assertTrue(winapi._lifted)

            # Focusing another app clears _lifted and settles back to desktop band.
            z_calls.clear()
            winapi._on_foreground(0, 0, other_app, 0, 0, 0, 0)
            self.assertFalse(winapi._lifted)
            self.assertIn((cal, winapi.HWND_NOTOPMOST), z_calls)
            self.assertIn((todo, winapi.HWND_NOTOPMOST), z_calls)
            self.assertEqual(len(band_calls), 1)

    def test_on_screen_requires_full_header_height_on_monitor(self):
        def fake_monitor(pt, _flags):
            return 1 if (0 <= pt.x < 1920 and 0 <= pt.y < 1080) else 0

        with patch.object(winapi.user32, "MonitorFromPoint", side_effect=fake_monitor):
            self.assertTrue(winapi.on_screen(100, 100, 320))
            self.assertTrue(winapi.on_screen(1600, 1040, 320))
            # y=1075 has top pixel on-screen, but header extends past y=1080 -> off-screen.
            self.assertFalse(winapi.on_screen(100, 1075, 320))

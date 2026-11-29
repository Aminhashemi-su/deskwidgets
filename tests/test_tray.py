"""Tray command dispatch and the icon handle. The icon is removed before the test ends."""

import ctypes
import threading
import unittest
from ctypes import wintypes

from deskwidgets import winapi
from deskwidgets.tray import (
    CMD_CALENDAR,
    CMD_EXIT,
    CMD_REFRESH,
    CMD_STARTUP,
    CMD_TODO,
    WS_EX_TOOLWINDOW,
    WS_POPUP,
    _NotifyIconData,
    anchor_point,
)
from deskwidgets.tray import Tray

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.GetParent.argtypes = [wintypes.HWND]
user32.GetParent.restype = wintypes.HWND
user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindowVisible.restype = wintypes.BOOL
GWL_STYLE = -16
GWL_EXSTYLE = -20


class AnchorTests(unittest.TestCase):
    def test_point_is_signed_so_a_left_monitor_stays_negative(self):
        packed = (1000 << 16) | (0xFFEC & 0xFFFF)
        self.assertEqual(anchor_point(packed), (-20, 1000))

    def test_notify_struct_is_the_64_bit_size_shell_expects(self):
        self.assertEqual(ctypes.sizeof(_NotifyIconData), 976)


class CommandTests(unittest.TestCase):
    def test_menu_commands_schedule_the_matching_callback(self):
        calls = []
        scheduled = []
        tray = Tray(
            post=scheduled.append,
            on_show=lambda: calls.append("show"),
            on_exit=lambda: calls.append("exit"),
            on_calendar=lambda shown: calls.append(("calendar", shown)),
            on_todo=lambda shown: calls.append(("todo", shown)),
            on_refresh=lambda: calls.append("refresh"),
            on_startup=lambda enabled: calls.append(("startup", enabled)),
            show_calendar=True,
            show_todo=False,
            startup=False,
        )
        try:
            self.assertTrue(tray.added)
            self.assertEqual(tray._thread.name, "desk-tray")
            self.assertTrue(tray._thread.daemon)
            self.assertNotEqual(tray._thread.ident, threading.current_thread().ident)
            self.assertFalse(user32.IsWindowVisible(tray._hwnd))
            self.assertFalse(user32.GetParent(tray._hwnd))
            style = user32.GetWindowLongPtrW(tray._hwnd, GWL_STYLE) & 0xFFFFFFFF
            exstyle = user32.GetWindowLongPtrW(tray._hwnd, GWL_EXSTYLE) & 0xFFFFFFFF
            self.assertTrue(style & WS_POPUP)
            self.assertTrue(exstyle & WS_EX_TOOLWINDOW)
            tray.apply(CMD_CALENDAR)
            tray.apply(CMD_TODO)
            tray.apply(CMD_STARTUP)
            tray.apply(CMD_REFRESH)
            tray.apply(CMD_EXIT)
            self.assertEqual(calls, [])
            for done in scheduled:
                done(None, None)
            self.assertEqual(
                calls,
                [
                    ("calendar", False),
                    ("todo", True),
                    ("startup", True),
                    "refresh",
                    "exit",
                ],
            )
        finally:
            tray.remove()
            self.assertFalse(tray.added)

    def test_left_click_message_asks_to_show_once(self):
        calls = []
        tray = Tray(
            post=lambda done: done(None, None),
            on_show=lambda: calls.append("show"),
            on_exit=lambda: None,
            on_calendar=lambda _shown: None,
            on_todo=lambda _shown: None,
            on_refresh=lambda: None,
            on_startup=lambda _enabled: None,
            show_calendar=True,
            show_todo=True,
            startup=False,
        )
        try:
            from deskwidgets.tray import NIN_SELECT, WM_LBUTTONUP, CALLBACK_MESSAGE

            tray.on_message(CALLBACK_MESSAGE, 0, NIN_SELECT)
            tray.on_message(CALLBACK_MESSAGE, 0, WM_LBUTTONUP)
            self.assertEqual(calls, ["show"])
        finally:
            tray.remove()


class StartupCommandTests(unittest.TestCase):
    def test_command_quotes_this_repos_pythonw(self):
        command = winapi.app_command()
        self.assertIn("pythonw.exe", command)
        self.assertIn("run.pyw", command)
        self.assertTrue(command.startswith('"'))

    def test_tray_retries_nim_add_on_timer_when_taskbar_not_ready(self):
        from unittest import mock
        from deskwidgets import tray as tray_mod

        attempts = []

        def fake_notify(action, _data):
            attempts.append(action)
            # First NIM_ADD fails (taskbar not ready at login), retry succeeds.
            if action == tray_mod.NIM_ADD and len(attempts) == 1:
                return False
            return True

        with (
            mock.patch.object(tray_mod.shell32, "Shell_NotifyIconW", side_effect=fake_notify),
            mock.patch.object(tray_mod.user32, "SetTimer", return_value=1) as set_timer,
            mock.patch.object(tray_mod.user32, "KillTimer", return_value=True) as kill_timer,
        ):
            t = Tray(
                post=lambda _fn: None,
                on_show=lambda: None,
                on_exit=lambda: None,
                on_calendar=lambda _s: None,
                on_todo=lambda _s: None,
                on_refresh=lambda: None,
                on_startup=lambda _e: None,
                show_calendar=True,
                show_todo=True,
                startup=False,
            )
            try:
                self.assertFalse(t.added)
                set_timer.assert_called_once()
                t.on_message(tray_mod.WM_TIMER, 1, 0)
                self.assertTrue(t.added)
                self.assertGreaterEqual(kill_timer.call_count, 1)
            finally:
                t.remove()

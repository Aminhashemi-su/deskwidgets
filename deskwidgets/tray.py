"""The tray icon, on its own thread, with a native menu.

A window procedure inside Tk's message loop aborts the process, so this window
has its own thread and its own loop. The thread never calls tkinter: every
command goes to the Tk thread through the worker queue. ctypes only: no pystray.
"""

import ctypes
import os
import threading
import time
from ctypes import wintypes

from deskwidgets import config, log

user32 = ctypes.WinDLL("user32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WM_NULL = 0x0000
WM_CONTEXTMENU = 0x007B
WM_TIMER = 0x0113
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_USER = 0x0400
WM_APP = 0x8000
NIN_SELECT = WM_USER + 0
NIN_KEYSELECT = WM_USER + 1
CALLBACK_MESSAGE = WM_APP + 1
_WM_START = WM_APP + 2

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002
NIM_SETVERSION = 0x00000004
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
NIF_SHOWTIP = 0x00000080
NOTIFYICON_VERSION_4 = 4

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
SM_CXSMICON = 49
SM_CYSMICON = 50

WS_POPUP = 0x80000000
WS_EX_TOOLWINDOW = 0x00000080

MF_STRING = 0x00000000
MF_SEPARATOR = 0x00000800
MF_CHECKED = 0x00000008
TPM_RIGHTBUTTON = 0x0002
TPM_RETURNCMD = 0x0100

ERROR_CLASS_ALREADY_EXISTS = 1410
_CLASS_NAME = f"{config.APP_NAME}.Tray"
_TIP = config.TRAY_TIP
_ICON_ID = 1

CMD_CALENDAR = 1
CMD_TODO = 2
CMD_STARTUP = 3
CMD_REFRESH = 4
CMD_EXIT = 5
CMD_GLASS = 6

_WNDPROC = ctypes.WINFUNCTYPE(
    ctypes.c_ssize_t,
    wintypes.HWND,
    wintypes.UINT,
    wintypes.WPARAM,
    wintypes.LPARAM,
)


class _Guid(ctypes.Structure):
    _fields_ = (
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", wintypes.BYTE * 8),
    )


class _NotifyIconData(ctypes.Structure):
    _fields_ = (
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HICON),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("uVersion", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", _Guid),
        ("hBalloonIcon", wintypes.HICON),
    )


class _WndClass(ctypes.Structure):
    _fields_ = (
        ("style", wintypes.UINT),
        ("lpfnWndProc", _WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
    )


def _bind():
    user32.RegisterClassW.argtypes = [ctypes.POINTER(_WndClass)]
    user32.RegisterClassW.restype = wintypes.ATOM
    user32.CreateWindowExW.argtypes = [
        wintypes.DWORD,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.HWND,
        wintypes.HMENU,
        wintypes.HINSTANCE,
        wintypes.LPVOID,
    ]
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.DefWindowProcW.restype = ctypes.c_ssize_t
    user32.DestroyWindow.argtypes = [wintypes.HWND]
    user32.DestroyWindow.restype = wintypes.BOOL
    user32.LoadImageW.argtypes = [
        wintypes.HINSTANCE,
        wintypes.LPCWSTR,
        wintypes.UINT,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    user32.LoadImageW.restype = wintypes.HANDLE
    user32.DestroyIcon.argtypes = [wintypes.HICON]
    user32.DestroyIcon.restype = wintypes.BOOL
    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    user32.GetSystemMetrics.restype = ctypes.c_int
    user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
    user32.RegisterWindowMessageW.restype = wintypes.UINT
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.CreatePopupMenu.argtypes = []
    user32.CreatePopupMenu.restype = wintypes.HMENU
    user32.DestroyMenu.argtypes = [wintypes.HMENU]
    user32.DestroyMenu.restype = wintypes.BOOL
    user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
    user32.AppendMenuW.restype = wintypes.BOOL
    user32.TrackPopupMenu.argtypes = [
        wintypes.HMENU,
        wintypes.UINT,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.HWND,
        ctypes.c_void_p,
    ]
    user32.TrackPopupMenu.restype = ctypes.c_uint
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.PostMessageW.restype = wintypes.BOOL
    user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    user32.GetMessageW.restype = ctypes.c_int
    user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.TranslateMessage.restype = wintypes.BOOL
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.DispatchMessageW.restype = ctypes.c_ssize_t
    user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    user32.GetCursorPos.restype = wintypes.BOOL
    user32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]
    user32.SetTimer.restype = ctypes.c_size_t
    user32.KillTimer.argtypes = [wintypes.HWND, ctypes.c_size_t]
    user32.KillTimer.restype = wintypes.BOOL
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE
    shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(_NotifyIconData)]
    shell32.Shell_NotifyIconW.restype = wintypes.BOOL


_bind()

# One window procedure for the life of the process. RegisterClassW stores the
# pointer, so this object has to stay reachable or Windows will call into freed memory.
_active = None


def _window_proc(hwnd, msg, wparam, lparam):
    tray = _active
    if tray is not None and int(tray._hwnd or 0) == int(hwnd):
        result = tray.on_message(int(msg), wparam, lparam)
        if result is not None:
            return result
    return user32.DefWindowProcW(hwnd, msg, wparam, lparam)


_wndproc = _WNDPROC(_window_proc)
_class_ready = False


def anchor_point(wparam):
    """Signed screen point packed in the low 32 bits of wParam (version 4)."""
    value = int(wparam) & 0xFFFFFFFF
    x = value & 0xFFFF
    y = (value >> 16) & 0xFFFF
    if x >= 0x8000:
        x -= 0x10000
    if y >= 0x8000:
        y -= 0x10000
    return x, y


class Tray:
    def __init__(
        self,
        post,
        on_show,
        on_exit,
        on_calendar,
        on_todo,
        on_refresh,
        on_startup,
        show_calendar,
        show_todo,
        startup,
        on_glass=None,
        glass=False,
    ):
        global _active
        self._post = post
        self._on_show = on_show
        self._on_exit = on_exit
        self._on_calendar = on_calendar
        self._on_todo = on_todo
        self._on_refresh = on_refresh
        self._on_startup = on_startup
        self._on_glass = on_glass
        # Plain booleans. The Tk thread writes them; the menu only reads them.
        self.show_calendar = bool(show_calendar)
        self.show_todo = bool(show_todo)
        self.startup = bool(startup)
        self.glass = bool(glass)
        self._hwnd = None
        self._icon = None
        self.added = False
        self._version4 = False
        self._retries_left = 0
        self._shown_at = 0.0
        self._menu_at = 0.0
        self._ready = threading.Event()
        self._taskbar_message = user32.RegisterWindowMessageW("TaskbarCreated")
        _active = self
        self._thread = threading.Thread(target=self._run, name="desk-tray", daemon=True)
        self._thread.start()
        self._ready.wait(5)

    def on_message(self, msg, wparam, lparam):
        if msg == _WM_START:
            try:
                self._add()
            finally:
                self._ready.set()
            return 0
        if msg == self._taskbar_message:
            self._add()
            return 0
        if msg == WM_TIMER and int(wparam) == 1:
            if self.added or self._retries_left <= 0:
                user32.KillTimer(self._hwnd, 1)
                return 0
            self._retries_left -= 1
            self._add(retrying=True)
            if self.added or self._retries_left <= 0:
                user32.KillTimer(self._hwnd, 1)
            return 0
        if msg != CALLBACK_MESSAGE:
            return None
        code = int(lparam) & 0xFFFF
        if code in (WM_CONTEXTMENU, WM_RBUTTONUP):
            self._open_menu(wparam)
            return 0
        if code in (NIN_SELECT, NIN_KEYSELECT, WM_LBUTTONUP, WM_LBUTTONDBLCLK):
            self._left_click()
            return 0
        return 0

    def apply(self, command):
        """Queue one menu command. Called on the tray thread, after the menu has closed."""
        if command == CMD_CALENDAR:
            shown = not self.show_calendar
            self._hand(lambda: self._on_calendar(shown))
        elif command == CMD_TODO:
            shown = not self.show_todo
            self._hand(lambda: self._on_todo(shown))
        elif command == CMD_STARTUP:
            enabled = not self.startup
            self._hand(lambda: self._on_startup(enabled))
        elif command == CMD_GLASS and self._on_glass is not None:
            enabled = not self.glass
            self._hand(lambda: self._on_glass(enabled))
        elif command == CMD_REFRESH:
            self._hand(self._on_refresh)
        elif command == CMD_EXIT:
            self._hand(self._on_exit)

    def remove(self):
        """NIM_DELETE. Any thread may call it. The window thread needs no teardown."""
        global _active
        self._retries_left = 0
        if self._hwnd:
            user32.KillTimer(self._hwnd, 1)
        if self.added and self._hwnd:
            data = self._data(0)
            shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(data))
        self.added = False
        self._version4 = False
        if _active is self:
            _active = None

    def _hand(self, fn):
        self._post(lambda _value, _error, fn=fn: fn())

    def _run(self):
        self._hwnd = self._open_window()
        self._icon = self._load_icon()
        if not self._hwnd or not user32.PostMessageW(self._hwnd, _WM_START, 0, 0):
            self._ready.set()
            return
        message = wintypes.MSG()
        while True:
            code = user32.GetMessageW(ctypes.byref(message), None, 0, 0)
            if code <= 0:
                break
            user32.TranslateMessage(ctypes.byref(message))
            user32.DispatchMessageW(ctypes.byref(message))

    def _left_click(self):
        now = time.monotonic()
        if now - self._shown_at < 0.4:
            return
        self._shown_at = now
        self._hand(self._on_show)

    def _open_menu(self, wparam):
        now = time.monotonic()
        if now - self._menu_at < 0.4:
            return
        self._menu_at = now
        if self._version4:
            x, y = anchor_point(wparam)
            if x == 0 and y == 0:
                x, y = _cursor()
        else:
            x, y = _cursor()
        self._popup(x, y)

    def _popup(self, x, y):
        user32.SetForegroundWindow(self._hwnd)
        menu = user32.CreatePopupMenu()
        if not menu:
            return
        _item(menu, CMD_CALENDAR, "Calendar", self.show_calendar)
        _item(menu, CMD_TODO, "To Do", self.show_todo)
        if self._on_glass is not None:
            _item(menu, CMD_GLASS, "Glass", self.glass)
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        _item(menu, CMD_STARTUP, "Start with Windows", self.startup)
        _item(menu, CMD_REFRESH, "Refresh now", False)
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        _item(menu, CMD_EXIT, "Exit", False)
        command = user32.TrackPopupMenu(
            menu,
            TPM_RETURNCMD | TPM_RIGHTBUTTON,
            int(x),
            int(y),
            0,
            self._hwnd,
            None,
        )
        # The documented nudge so a tray menu actually dismisses.
        user32.PostMessageW(self._hwnd, WM_NULL, 0, 0)
        user32.DestroyMenu(menu)
        if command:
            self.apply(int(command))

    def _add(self, retrying=False):
        if not self._hwnd or not self._icon:
            return
        flags = NIF_MESSAGE | NIF_ICON | NIF_TIP | NIF_SHOWTIP
        data = self._data(flags)
        added = bool(shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(data)))
        if not added and retrying:
            # A busy Explorer can time out NIM_ADD yet still add the icon; then every later
            # NIM_ADD fails because it exists. NIM_MODIFY succeeds only if it really is there.
            added = bool(shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(data)))
        if not added:
            log.record("tray_add_failed", ctypes.get_last_error() % 1000)
            self.added = False
            if not retrying:
                self._retries_left = 8
                user32.SetTimer(self._hwnd, 1, 1500, None)
            return
        self._retries_left = 0
        user32.KillTimer(self._hwnd, 1)
        data.uVersion = NOTIFYICON_VERSION_4
        self._version4 = bool(shell32.Shell_NotifyIconW(NIM_SETVERSION, ctypes.byref(data)))
        if not self._version4:
            log.record("tray_version_failed", ctypes.get_last_error() % 1000)
        self.added = True

    def _data(self, flags):
        data = _NotifyIconData()
        data.cbSize = ctypes.sizeof(_NotifyIconData)
        data.hWnd = self._hwnd
        data.uID = _ICON_ID
        data.uFlags = flags
        data.uCallbackMessage = CALLBACK_MESSAGE
        data.hIcon = self._icon
        data.szTip = _TIP
        return data

    def _open_window(self):
        """Hidden top-level window. Message-only windows never see TaskbarCreated."""
        _ensure_class()
        hwnd = user32.CreateWindowExW(
            WS_EX_TOOLWINDOW,
            _CLASS_NAME,
            _TIP,
            WS_POPUP,
            0,
            0,
            0,
            0,
            None,
            None,
            kernel32.GetModuleHandleW(None),
            None,
        )
        if not hwnd:
            log.record("tray_window_failed", ctypes.get_last_error() % 1000)
            return None
        return hwnd

    def _load_icon(self):
        path = _icon_file()
        width = user32.GetSystemMetrics(SM_CXSMICON) or 16
        height = user32.GetSystemMetrics(SM_CYSMICON) or width
        handle = user32.LoadImageW(None, path, IMAGE_ICON, width, height, LR_LOADFROMFILE)
        if not handle:
            log.record("tray_icon_failed", ctypes.get_last_error() % 1000)
            return None
        return handle


def _ensure_class():
    global _class_ready
    if _class_ready:
        return
    window_class = _WndClass()
    window_class.lpfnWndProc = _wndproc
    window_class.hInstance = kernel32.GetModuleHandleW(None)
    window_class.lpszClassName = _CLASS_NAME
    atom = user32.RegisterClassW(ctypes.byref(window_class))
    if not atom and ctypes.get_last_error() != ERROR_CLASS_ALREADY_EXISTS:
        log.record("tray_class_failed", ctypes.get_last_error() % 1000)
        return
    _class_ready = True


def _item(menu, command, label, checked):
    flags = MF_STRING | (MF_CHECKED if checked else 0)
    user32.AppendMenuW(menu, flags, command, label)


def _icon_file():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(root, "assets", "tray.ico")


def _cursor():
    point = wintypes.POINT()
    if not user32.GetCursorPos(ctypes.byref(point)):
        return 0, 0
    return int(point.x), int(point.y)

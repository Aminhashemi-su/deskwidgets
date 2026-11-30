"""Window styles, z-order, the foreground hook, single instance, and the lock check."""

import ctypes
import os
import threading
import winreg
from ctypes import wintypes

from deskwidgets import config

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
shcore = ctypes.WinDLL("shcore", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)

GWL_EXSTYLE = -20
GCL_STYLE = -26
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000
LWA_ALPHA = 0x00000002
GWLP_HWNDPARENT = -8
CS_DROPSHADOW = 0x00020000
SW_HIDE = 0
SW_SHOWNA = 8
RDW_INVALIDATE = 0x0001
RDW_ERASE = 0x0004
RDW_ALLCHILDREN = 0x0080
RDW_FRAME = 0x0400
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
APP_USER_MODEL_ID = "Norvan.DeskWidgets"
HWND_TOP = 0
HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
GW_HWNDPREV = 3
GW_HWNDNEXT = 2
GA_ROOT = 2
EVENT_SYSTEM_FOREGROUND = 0x0003
WINEVENT_OUTOFCONTEXT = 0x0000
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWCP_ROUND = 2
DWMWA_BORDER_COLOR = 34
DWMWA_COLOR_NONE = 0xFFFFFFFE
REG_NOTIFY_CHANGE_LAST_SET = 0x00000004
_PERSONALIZE = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
SPI_GETWORKAREA = 0x0030
DESKTOP_SWITCHDESKTOP = 0x0100
CRYPTPROTECT_UI_FORBIDDEN = 0x01
ERROR_ALREADY_EXISTS = 183
INFINITE = 0xFFFFFFFF
ASFW_ANY = 0xFFFFFFFF
WAIT_OBJECT_0 = 0
MUTEX_NAME = f"Local\\{config.APP_NAME}.Instance"
EVENT_NAME = f"Local\\{config.APP_NAME}.Show"
# A login (--startup) launch that finds us already running asks to be adopted quietly:
# show the cards, but never take focus.
QUIET_EVENT_NAME = f"Local\\{config.APP_NAME}.ShowQuiet"

# Shadow style: "dwm" is a 1 px DwmExtendFrameIntoClientArea margin.
# "class" is CS_DROPSHADOW. "border" is a 1 px grey edge and no shadow.
SHADOW = "dwm"

_WINEVENTPROC = ctypes.WINFUNCTYPE(
    None,
    ctypes.c_void_p,
    ctypes.c_uint,
    ctypes.c_void_p,
    ctypes.c_long,
    ctypes.c_long,
    ctypes.c_uint,
    ctypes.c_uint,
)
_ENUMWND = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

_hook = None
_hook_proc = None
_lifted = False
_cards = {}
_cards_lock = threading.Lock()
_timers_lock = threading.Lock()
_recheck_timers = []
_release_timers = {}
_RECHECK_DELAYS = (0.05, 0.15, 0.4)


class _DataBlob(ctypes.Structure):
    _fields_ = (
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    )


class _Margins(ctypes.Structure):
    _fields_ = (
        ("cxLeftWidth", ctypes.c_int),
        ("cxRightWidth", ctypes.c_int),
        ("cyTopHeight", ctypes.c_int),
        ("cyBottomHeight", ctypes.c_int),
    )


class _Rect(ctypes.Structure):
    _fields_ = (
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    )


class _ThreadPowerThrottlingState(ctypes.Structure):
    _fields_ = (
        ("Version", wintypes.ULONG),
        ("ControlMask", wintypes.ULONG),
        ("StateMask", wintypes.ULONG),
    )


_THREAD_POWER_THROTTLING = 3
_THREAD_POWER_THROTTLING_VERSION = 1
_THREAD_POWER_THROTTLING_EXECUTION_SPEED = 0x1


def _bind():
    user32.GetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int]
    user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.SetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
    user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.GetClassLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int]
    user32.GetClassLongPtrW.restype = ctypes.c_size_t
    user32.SetClassLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_size_t]
    user32.SetClassLongPtrW.restype = ctypes.c_size_t
    user32.SetWindowPos.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_uint,
    ]
    user32.SetWindowPos.restype = ctypes.c_bool
    user32.GetClassNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
    user32.GetClassNameW.restype = ctypes.c_int
    user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
    user32.IsWindowVisible.restype = ctypes.c_bool
    user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
    user32.ShowWindow.restype = ctypes.c_bool
    user32.SetLayeredWindowAttributes.argtypes = [
        ctypes.c_void_p,
        wintypes.COLORREF,
        ctypes.c_ubyte,
        wintypes.DWORD,
    ]
    user32.SetLayeredWindowAttributes.restype = ctypes.c_bool
    user32.RedrawWindow.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_uint,
    ]
    user32.RedrawWindow.restype = ctypes.c_bool
    shell32.SetCurrentProcessExplicitAppUserModelID.argtypes = [wintypes.LPCWSTR]
    shell32.SetCurrentProcessExplicitAppUserModelID.restype = ctypes.c_long
    user32.EnumWindows.argtypes = [_ENUMWND, ctypes.c_void_p]
    user32.EnumWindows.restype = ctypes.c_bool
    user32.GetWindow.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    user32.GetWindow.restype = ctypes.c_void_p
    user32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    user32.GetAncestor.restype = ctypes.c_void_p
    user32.GetForegroundWindow.argtypes = []
    user32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.GetForegroundWindow.restype = ctypes.c_void_p
    user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.AllowSetForegroundWindow.argtypes = [wintypes.DWORD]
    user32.AllowSetForegroundWindow.restype = wintypes.BOOL
    user32.SetWinEventHook.argtypes = [
        ctypes.c_uint,
        ctypes.c_uint,
        ctypes.c_void_p,
        _WINEVENTPROC,
        ctypes.c_uint,
        ctypes.c_uint,
        ctypes.c_uint,
    ]
    user32.SetWinEventHook.restype = ctypes.c_void_p
    user32.UnhookWinEvent.argtypes = [ctypes.c_void_p]
    user32.UnhookWinEvent.restype = ctypes.c_bool
    user32.SystemParametersInfoW.argtypes = [
        ctypes.c_uint,
        ctypes.c_uint,
        ctypes.c_void_p,
        ctypes.c_uint,
    ]
    user32.SystemParametersInfoW.restype = ctypes.c_bool
    user32.MonitorFromPoint.argtypes = [wintypes.POINT, ctypes.c_uint]
    user32.MonitorFromPoint.restype = ctypes.c_void_p
    user32.OpenInputDesktop.argtypes = [ctypes.c_uint, ctypes.c_bool, ctypes.c_uint]
    user32.OpenInputDesktop.restype = ctypes.c_void_p
    user32.SwitchDesktop.argtypes = [ctypes.c_void_p]
    user32.SwitchDesktop.restype = ctypes.c_bool
    user32.CloseDesktop.argtypes = [ctypes.c_void_p]
    user32.CloseDesktop.restype = ctypes.c_bool
    dwmapi.DwmSetWindowAttribute.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint,
        ctypes.c_void_p,
        ctypes.c_uint,
    ]
    dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long
    dwmapi.DwmExtendFrameIntoClientArea.argtypes = [ctypes.c_void_p, ctypes.POINTER(_Margins)]
    dwmapi.DwmExtendFrameIntoClientArea.restype = ctypes.c_long
    shcore.SetProcessDpiAwareness.argtypes = [ctypes.c_int]
    shcore.SetProcessDpiAwareness.restype = ctypes.c_long
    user32.GetDpiForSystem.argtypes = []
    user32.GetDpiForSystem.restype = ctypes.c_uint
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, ctypes.c_wchar_p]
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.CreateEventW.argtypes = [
        ctypes.c_void_p,
        wintypes.BOOL,
        wintypes.BOOL,
        ctypes.c_wchar_p,
    ]
    kernel32.CreateEventW.restype = ctypes.c_void_p
    kernel32.SetEvent.argtypes = [ctypes.c_void_p]
    kernel32.SetEvent.restype = wintypes.BOOL
    kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    kernel32.WaitForSingleObject.restype = ctypes.c_uint
    kernel32.WaitForMultipleObjects.argtypes = [
        ctypes.c_uint,
        ctypes.POINTER(ctypes.c_void_p),
        wintypes.BOOL,
        ctypes.c_uint,
    ]
    kernel32.WaitForMultipleObjects.restype = ctypes.c_uint
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = wintypes.BOOL
    advapi32.RegNotifyChangeKeyValue.argtypes = [
        ctypes.c_void_p,
        ctypes.c_bool,
        ctypes.c_uint,
        ctypes.c_void_p,
        ctypes.c_bool,
    ]
    advapi32.RegNotifyChangeKeyValue.restype = ctypes.c_long
    crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DataBlob),
        wintypes.LPCWSTR,
        ctypes.POINTER(_DataBlob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DataBlob),
    ]
    crypt32.CryptProtectData.restype = wintypes.BOOL
    crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DataBlob),
        ctypes.POINTER(wintypes.LPWSTR),
        ctypes.POINTER(_DataBlob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DataBlob),
    ]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    kernel32.GetCurrentProcess.argtypes = []
    kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    kernel32.GetCurrentThread.argtypes = []
    kernel32.GetCurrentThread.restype = ctypes.c_void_p
    kernel32.SetProcessWorkingSetSizeEx.argtypes = [
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_size_t,
        wintypes.DWORD,
    ]
    kernel32.SetProcessWorkingSetSizeEx.restype = wintypes.BOOL
    if hasattr(kernel32, "SetThreadInformation"):
        kernel32.SetThreadInformation.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        kernel32.SetThreadInformation.restype = wintypes.BOOL
    if hasattr(kernel32, "GetCurrentPackageFullName"):
        kernel32.GetCurrentPackageFullName.argtypes = [
            ctypes.POINTER(wintypes.UINT),
            wintypes.LPWSTR,
        ]
        kernel32.GetCurrentPackageFullName.restype = wintypes.LONG


_bind()

_mutex = None
_show_event = None
_quiet_event = None
_STARTUP_TASK_ID = "DeskLiteWidgetsStartup"
_ERROR_INSUFFICIENT_BUFFER = 122


def is_packaged():
    """True when running inside an MSIX/Store package identity."""
    if not hasattr(kernel32, "GetCurrentPackageFullName"):
        return False
    length = wintypes.UINT(0)
    rc = int(kernel32.GetCurrentPackageFullName(ctypes.byref(length), None))
    return rc in (0, _ERROR_INSUFFICIENT_BUFFER)


def set_app_user_model_id(app_id=APP_USER_MODEL_ID):
    """Give this process its own identity so Windows doesn't group windows under Python."""
    if is_packaged():
        return 0
    return int(shell32.SetCurrentProcessExplicitAppUserModelID(app_id))


def icon_path():
    """Path to the repo's app icon (assets/tray.ico)."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(root, "assets", "tray.ico")


def set_dpi_aware():
    # 1 = PROCESS_SYSTEM_DPI_AWARE. Ignore failure if awareness is already set.
    shcore.SetProcessDpiAwareness(1)


def dpi_scale():
    dpi = user32.GetDpiForSystem() or 96
    return dpi / 96


def window_origin(hwnd):
    """Top-left of a window in screen pixels, or None.

    Unlike Tk's winfo_x/winfo_y this is right for a card that is withdrawn and has never
    been shown (Tk then reports a made-up default spot such as 52,52).
    """
    if not hwnd:
        return None
    rect = wintypes.RECT()
    if not user32.GetWindowRect(ctypes.c_void_p(int(hwnd)), ctypes.byref(rect)):
        return None
    return rect.left, rect.top


def work_area():
    rect = _Rect()
    user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0)
    return rect.left, rect.top, rect.right, rect.bottom


def on_screen(x, y, width, header_height=40):
    """True when the card's draggable header span hits a monitor."""
    flags = 0  # MONITOR_DEFAULTTONULL
    x1, x2 = int(x), int(x + max(1, width) - 1)
    y1, y2 = int(y), int(y + max(1, header_height) - 1)
    return (
        bool(user32.MonitorFromPoint(wintypes.POINT(x1, y1), flags))
        and bool(user32.MonitorFromPoint(wintypes.POINT(x2, y1), flags))
        and bool(user32.MonitorFromPoint(wintypes.POINT(x1, y2), flags))
        and bool(user32.MonitorFromPoint(wintypes.POINT(x2, y2), flags))
    )


def session_locked():
    """True when SwitchDesktop cannot reach the input desktop."""
    desktop = user32.OpenInputDesktop(0, False, DESKTOP_SWITCHDESKTOP)
    if not desktop:
        return True
    try:
        return not bool(user32.SwitchDesktop(desktop))
    finally:
        user32.CloseDesktop(desktop)


def _apply_dwm(handle, dark):
    preference = ctypes.c_int(DWMWCP_ROUND)
    dwmapi.DwmSetWindowAttribute(
        handle,
        DWMWA_WINDOW_CORNER_PREFERENCE,
        ctypes.byref(preference),
        ctypes.sizeof(preference),
    )
    border = ctypes.c_uint(DWMWA_COLOR_NONE)
    dwmapi.DwmSetWindowAttribute(
        handle,
        DWMWA_BORDER_COLOR,
        ctypes.byref(border),
        ctypes.sizeof(border),
    )
    if SHADOW == "dwm":
        margins = _Margins(1, 1, 1, 1)
        dwmapi.DwmExtendFrameIntoClientArea(handle, ctypes.byref(margins))
    set_immersive_dark(int(handle.value), dark)


def prepare_tooltip(hwnd, dark=False):
    """Style a hover tooltip: no taskbar, no focus steal, click-through, rounded, topmost."""
    if not hwnd:
        return
    handle = ctypes.c_void_p(int(hwnd))
    style = user32.GetWindowLongPtrW(handle, GWL_EXSTYLE)
    style = (style | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TRANSPARENT) & ~WS_EX_APPWINDOW
    user32.SetWindowLongPtrW(handle, GWL_EXSTYLE, style)
    _apply_dwm(handle, dark)
    user32.SetWindowPos(
        handle,
        ctypes.c_void_p(HWND_TOPMOST),
        0,
        0,
        0,
        0,
        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_FRAMECHANGED,
    )


def ensure_tool_window(hwnd):
    """Ensure WS_EX_TOOLWINDOW is set and WS_EX_APPWINDOW is cleared.

    If a visible window ever lost WS_EX_TOOLWINDOW, toggle visibility around the
    style change so Explorer drops any taskbar button. No-op when already set.
    """
    if not hwnd:
        return
    handle = ctypes.c_void_p(int(hwnd))
    style = user32.GetWindowLongPtrW(handle, GWL_EXSTYLE)
    fixed = card_exstyle(style)
    if fixed == style:
        return
    visible = bool(user32.IsWindowVisible(handle))
    if visible:
        user32.ShowWindow(handle, SW_HIDE)
    user32.SetWindowLongPtrW(handle, GWL_EXSTYLE, fixed)
    _frame_changed(handle)
    if visible:
        user32.ShowWindow(handle, SW_SHOWNA)


def prepare_card(hwnd, layer=0, dark=False):
    handle = ctypes.c_void_p(int(hwnd))
    ensure_tool_window(int(hwnd))
    _frame_changed(handle)
    _apply_dwm(handle, dark)
    if SHADOW == "class":
        current = user32.GetClassLongPtrW(handle, GCL_STYLE)
        user32.SetClassLongPtrW(handle, GCL_STYLE, current | CS_DROPSHADOW)
        _frame_changed(handle)
    register_card(int(hwnd), pinned=False, layer=layer)
    place_on_desktop(int(hwnd))


def set_card_alpha(hwnd, alpha, dark):
    """Whole-card opacity via Win32 so WS_EX_TOOLWINDOW is never dropped.

    Tk's attributes('-alpha') rewrites GWL_EXSTYLE without WS_EX_TOOLWINDOW;
    if the card is visible at that moment, Explorer adds a taskbar button that
    SWP_FRAMECHANGED alone won't remove.
    """
    if not hwnd:
        return
    handle = ctypes.c_void_p(int(hwnd))
    clamped = max(0.0, min(1.0, float(alpha)))
    layered = clamped < 1.0
    style = user32.GetWindowLongPtrW(handle, GWL_EXSTYLE)
    fixed = card_exstyle(style, layered=layered)
    was_tool = bool(style & WS_EX_TOOLWINDOW) and not bool(style & WS_EX_APPWINDOW)
    was_layered = bool(style & WS_EX_LAYERED)
    if fixed != style:
        visible = bool(user32.IsWindowVisible(handle))
        if visible and not was_tool:
            user32.ShowWindow(handle, SW_HIDE)
        user32.SetWindowLongPtrW(handle, GWL_EXSTYLE, fixed)
        if visible and not was_tool:
            _frame_changed(handle)
            user32.ShowWindow(handle, SW_SHOWNA)
    if layered:
        level = max(0, min(255, round(clamped * 255)))
        user32.SetLayeredWindowAttributes(handle, 0, level, LWA_ALPHA)
    elif was_layered:
        user32.RedrawWindow(
            handle, None, None, RDW_ERASE | RDW_INVALIDATE | RDW_FRAME | RDW_ALLCHILDREN
        )
    _apply_dwm(handle, dark)
    _frame_changed(handle)


def refresh_card_style(hwnd, dark):
    """Re-assert tool-window style, round corners, no grey outline, and dark frame."""
    if not hwnd:
        return
    handle = ctypes.c_void_p(int(hwnd))
    ensure_tool_window(int(hwnd))
    _apply_dwm(handle, dark)
    _frame_changed(handle)


def card_exstyle(style, layered=None):
    """A tool window: no taskbar button, no Alt+Tab entry.

    When `layered` is True/False, add or clear WS_EX_LAYERED without losing WS_EX_TOOLWINDOW.
    """
    fixed = (style | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW
    if layered is True:
        fixed |= WS_EX_LAYERED
    elif layered is False:
        fixed &= ~WS_EX_LAYERED
    return fixed


def register_card(hwnd, pinned, layer=0):
    with _cards_lock:
        _cards[int(hwnd)] = {"pinned": bool(pinned), "layer": int(layer)}


def set_pinned(hwnd, pinned):
    hwnd = int(hwnd)
    with _cards_lock:
        info = _cards.get(hwnd)
        if info is None:
            return
        info["pinned"] = bool(pinned)
    if pinned:
        _raise_pinned()
    else:
        _z(hwnd, HWND_NOTOPMOST)
        restack_desktop()


def set_immersive_dark(hwnd, dark):
    """Ask DWM to draw the shadow and corners for a dark window. 0 in light mode."""
    flag = ctypes.c_int(1 if dark else 0)
    dwmapi.DwmSetWindowAttribute(
        ctypes.c_void_p(int(hwnd)),
        DWMWA_USE_IMMERSIVE_DARK_MODE,
        ctypes.byref(flag),
        ctypes.sizeof(flag),
    )


def place_on_desktop(hwnd):
    restack_desktop()


def restack_desktop():
    """Keep the higher layer (To Do) above the lower one (calendar), both above the shell.

    The calendar's shadow then falls behind the To Do card instead of across its top.
    """
    with _cards_lock:
        cards = [(info["layer"], hwnd) for hwnd, info in _cards.items() if not info["pinned"]]
    if _lifted:
        for _layer, hwnd in sorted(cards):
            _z(hwnd, HWND_TOPMOST)
        return
    _place_band(cards)


def cards_have_foreground():
    """True when one of the registered widget cards owns foreground focus."""
    front = user32.GetForegroundWindow()
    if not front:
        return False
    root = int(user32.GetAncestor(front, GA_ROOT) or front)
    return root in _our_hwnds()


def lift_cards(hwnds, focus=False):
    """Put these cards above other windows; return True when foreground focus landed on a card."""
    global _lifted
    ordered = [int(hwnd) for hwnd in hwnds if hwnd]
    if not ordered:
        return False
    _lifted = True
    for hwnd in ordered:
        _z(hwnd, HWND_TOPMOST)
    if not focus:
        return False
    user32.SetForegroundWindow(ctypes.c_void_p(ordered[-1]))
    return cards_have_foreground()


def settle_cards():
    """Pinned cards stay on top. The others return to just above the desktop."""
    global _lifted
    _lifted = False
    with _cards_lock:
        cards = {card: dict(info) for card, info in _cards.items()}
    for _layer, card in sorted(
        (info["layer"], card) for card, info in cards.items() if info["pinned"]
    ):
        _z(card, HWND_TOPMOST)
    for _layer, card in sorted(
        (info["layer"], card) for card, info in cards.items() if not info["pinned"]
    ):
        _z(card, HWND_NOTOPMOST)
    restack_desktop()


def apps_use_light_theme():
    """True when Windows apps are in light mode. Missing key means light."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _PERSONALIZE) as key:
            value, _kind = winreg.QueryValueEx(key, "AppsUseLightTheme")
        return int(value) != 0
    except (OSError, TypeError, ValueError):
        return True


def accent_colour():
    """The Windows accent colour as '#RRGGBB', or None. DWM stores it as 0xAABBGGRR."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\DWM") as key:
            value, _kind = winreg.QueryValueEx(key, "AccentColor")
        value = int(value) & 0xFFFFFFFF
    except (OSError, TypeError, ValueError):
        return None
    red, green, blue = value & 0xFF, (value >> 8) & 0xFF, (value >> 16) & 0xFF
    return f"#{red:02X}{green:02X}{blue:02X}"


def watch_personalize(on_change):
    """Block a daemon thread on the Personalize key. No polling, no CPU while it waits.

    RegNotifyChangeKeyValue with fAsynchronous false does not return until a value
    changes. The callback hands the work to the Tk thread; this thread never draws.
    """
    def loop():
        while True:
            try:
                key = winreg.OpenKey(
                    winreg.HKEY_CURRENT_USER,
                    _PERSONALIZE,
                    0,
                    winreg.KEY_NOTIFY,
                )
            except OSError:
                return
            try:
                status = advapi32.RegNotifyChangeKeyValue(
                    ctypes.c_void_p(int(key)),
                    False,
                    REG_NOTIFY_CHANGE_LAST_SET,
                    None,
                    False,
                )
            finally:
                winreg.CloseKey(key)
            if status != 0:
                return
            on_change()

    threading.Thread(target=loop, name="desk-theme", daemon=True).start()


def install_hook():
    global _hook, _hook_proc
    if _hook:
        return
    _hook_proc = _WINEVENTPROC(_on_foreground)
    _hook = user32.SetWinEventHook(
        EVENT_SYSTEM_FOREGROUND,
        EVENT_SYSTEM_FOREGROUND,
        None,
        _hook_proc,
        0,
        0,
        WINEVENT_OUTOFCONTEXT,
    )


def unhook():
    global _hook, _hook_proc, _lifted
    _lifted = False
    _cancel_rechecks()
    _release_all_owners()
    if _hook:
        user32.UnhookWinEvent(_hook)
        _hook = None
    _hook_proc = None


def claim_instance(on_show, wake=True, quiet=False):
    """Return False when another instance already owns the mutex.

    The first instance waits on the show events and calls on_show(quiet). A later instance
    signals one of them: the quiet one for a login launch, none at all when `wake` is False
    (a COM launch for the Widgets board must never pop up the cards).
    """
    global _mutex, _show_event, _quiet_event
    _mutex = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    # No handle (e.g. access denied because an elevated copy owns it) also means "taken".
    if not _mutex or ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        if _mutex:
            kernel32.CloseHandle(_mutex)
        _mutex = None
        if not wake:
            return False
        if not quiet:
            user32.AllowSetForegroundWindow(ASFW_ANY)
        event = kernel32.CreateEventW(None, False, False, QUIET_EVENT_NAME if quiet else EVENT_NAME)
        if event:
            kernel32.SetEvent(event)
            kernel32.CloseHandle(event)
        return False
    _show_event = kernel32.CreateEventW(None, False, False, EVENT_NAME)
    _quiet_event = kernel32.CreateEventW(None, False, False, QUIET_EVENT_NAME)
    if not _show_event or not _quiet_event:
        return True  # we still own the mutex; a second launch just cannot wake us
    handles = (ctypes.c_void_p * 2)(_show_event, _quiet_event)

    def wait():
        while True:
            # WAIT_FAILED would otherwise spin on_show() forever.
            index = kernel32.WaitForMultipleObjects(2, handles, False, INFINITE) - WAIT_OBJECT_0
            if index not in (0, 1):
                return
            on_show(index == 1)

    threading.Thread(target=wait, name="desk-show", daemon=True).start()
    return True


_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_RUN_VALUE = config.APP_NAME


def app_command():
    """pythonw plus run.pyw, both quoted. This is the Start with Windows command."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    pythonw = os.path.join(root, ".venv", "Scripts", "pythonw.exe")
    script = os.path.join(root, "run.pyw")
    return f'"{pythonw}" "{script}" --startup'


def _legacy_app_command():
    return app_command()[: -len(" --startup")]


# The StartupTask query costs a WinRT round trip on a helper thread (Tk waits for it), so
# read it once and refresh it only when the user opens a menu or changes the setting.
_startup_cache = None


def forget_startup_state():
    global _startup_cache
    _startup_cache = None


def starts_with_windows():
    global _startup_cache
    if _startup_cache is None:
        value = _read_starts_with_windows()
        if value is None:
            return False  # unknown right now (WinRT timed out): ask again next time
        _startup_cache = value
    return _startup_cache


def _read_starts_with_windows():
    if is_packaged():
        return _msix_startup_state()
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
            value, _kind = winreg.QueryValueEx(key, _RUN_VALUE)
    except OSError:
        return False
    return value in (app_command(), _legacy_app_command())


def set_starts_with_windows(enabled):
    """Start with Windows: MSIX StartupTask when packaged, HKCU Run when unpackaged.

    Returns the effective enabled state (in MSIX, Windows may deny enabling if the
    user disabled startup in Settings/Task Manager).
    """
    global _startup_cache
    _startup_cache = _write_starts_with_windows(bool(enabled))
    return _startup_cache


def _write_starts_with_windows(enabled):
    if is_packaged():
        return bool(_set_msix_startup_enabled(enabled))
    if enabled:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
            winreg.SetValueEx(key, _RUN_VALUE, 0, winreg.REG_SZ, app_command())
        return True
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, _RUN_VALUE)
    except OSError:
        return False
    return False


class _GUID(ctypes.Structure):
    _fields_ = (
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    )


def _guid(d1, d2, d3, d4):
    return _GUID(d1, d2, d3, (ctypes.c_ubyte * 8)(*d4))


_IID_STARTUP_TASK_STATICS = _guid(
    0xEE5B60BD, 0xA148, 0x41A7, (0xB2, 0x6E, 0xE8, 0xB8, 0x8A, 0x1E, 0x62, 0xF8)
)
_IID_ASYNC_INFO = _guid(
    0x00000036, 0x0000, 0x0000, (0xC0, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x46)
)
_combase_lock = threading.Lock()
_combase_dll = None


def _load_combase():
    global _combase_dll
    with _combase_lock:
        if _combase_dll is not None:
            return _combase_dll
        try:
            dll = ctypes.WinDLL("combase", use_last_error=True)
        except OSError:
            return None
        dll.RoInitialize.argtypes = [ctypes.c_int]
        dll.RoInitialize.restype = ctypes.c_long
        dll.RoUninitialize.argtypes = []
        dll.RoUninitialize.restype = None
        dll.WindowsCreateString.argtypes = [
            wintypes.LPCWSTR,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        dll.WindowsCreateString.restype = ctypes.c_long
        dll.WindowsDeleteString.argtypes = [ctypes.c_void_p]
        dll.WindowsDeleteString.restype = ctypes.c_long
        dll.RoGetActivationFactory.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(_GUID),
            ctypes.POINTER(ctypes.c_void_p),
        ]
        dll.RoGetActivationFactory.restype = ctypes.c_long
        _combase_dll = dll
        return dll


def _com_vcall(ptr, index, restype, *argtypes_and_vals):
    vtable = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    argtypes = [ctypes.c_void_p] + [t for t, _ in argtypes_and_vals]
    args = [ptr] + [v for _, v in argtypes_and_vals]
    fn = ctypes.WINFUNCTYPE(restype, *argtypes)(vtable[index])
    return fn(*args)


def _com_release(ptr):
    if ptr:
        _com_vcall(ptr, 2, wintypes.ULONG)


def _winrt_wait_op(op_ptr, result_ctype, timeout_sec=3.0):
    """Poll IAsyncInfo.Status until Completed (1), then call IAsyncOperation.GetResults."""
    import time

    async_info = ctypes.c_void_p()
    hr = _com_vcall(
        op_ptr,
        0,
        ctypes.c_long,
        (ctypes.POINTER(_GUID), ctypes.byref(_IID_ASYNC_INFO)),
        (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(async_info)),
    )
    if hr < 0 or not async_info.value:
        return None
    completed = False
    try:
        deadline = time.monotonic() + timeout_sec
        status = ctypes.c_int32(0)
        while True:
            hr = _com_vcall(
                async_info.value,
                7,
                ctypes.c_long,
                (ctypes.POINTER(ctypes.c_int32), ctypes.byref(status)),
            )
            if hr < 0:
                return None
            if status.value == 1:  # AsyncStatus.Completed
                completed = True
                break
            if status.value in (2, 3) or time.monotonic() >= deadline:
                return None
            time.sleep(0.01)
        out = result_ctype()
        hr = _com_vcall(
            op_ptr,
            8,
            ctypes.c_long,
            (ctypes.POINTER(result_ctype), ctypes.byref(out)),
        )
        return out.value if hr >= 0 else None
    finally:
        if completed:
            try:
                _com_vcall(async_info.value, 10, ctypes.c_long)  # IAsyncInfo::Close
            except Exception:
                pass
        _com_release(async_info.value)


def _with_msix_startup_task_mta(action):
    """Execute `action(task_ptr)` inside an MTA apartment against StartupTask."""
    combase = _load_combase()
    if combase is None:
        return None
    init_hr = combase.RoInitialize(1)  # RO_INIT_MULTITHREADED
    should_uninit = init_hr in (0, 1)
    # 0x80010106 == RPC_E_CHANGED_MODE (already initialized); fail closed on other errors.
    if init_hr < 0 and (init_hr & 0xFFFFFFFF) != 0x80010106:
        return None
    class_hs = ctypes.c_void_p()
    task_hs = ctypes.c_void_p()
    statics = ctypes.c_void_p()
    op = ctypes.c_void_p()
    task_ptr = None
    try:
        cls_name = "Windows.ApplicationModel.StartupTask"
        if combase.WindowsCreateString(cls_name, len(cls_name), ctypes.byref(class_hs)) < 0:
            return None
        if combase.RoGetActivationFactory(
            class_hs, ctypes.byref(_IID_STARTUP_TASK_STATICS), ctypes.byref(statics)
        ) < 0 or not statics.value:
            return None
        if combase.WindowsCreateString(_STARTUP_TASK_ID, len(_STARTUP_TASK_ID), ctypes.byref(task_hs)) < 0:
            return None
        # IStartupTaskStatics::GetAsync (vtable index 7)
        if _com_vcall(
            statics.value,
            7,
            ctypes.c_long,
            (ctypes.c_void_p, task_hs),
            (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(op)),
        ) < 0 or not op.value:
            return None
        task_ptr = _winrt_wait_op(op.value, ctypes.c_void_p)
        if not task_ptr:
            return None
        return action(task_ptr)
    except Exception:
        return None
    finally:
        _com_release(task_ptr)
        _com_release(op.value)
        _com_release(statics.value)
        if task_hs.value:
            combase.WindowsDeleteString(task_hs)
        if class_hs.value:
            combase.WindowsDeleteString(class_hs)
        if should_uninit:
            combase.RoUninitialize()


def _with_msix_startup_task(action):
    """Run WinRT StartupTask call on a short-lived MTA thread so Tk's STA never blocks."""
    box = [None]

    def runner():
        box[0] = _with_msix_startup_task_mta(action)

    thread = threading.Thread(target=runner, name="desk-startup-task", daemon=True)
    thread.start()
    thread.join(timeout=4.0)
    return box[0]


def _msix_startup_enabled():
    return bool(_msix_startup_state())


def _msix_startup_state():
    """True/False, or None when StartupTask could not be read."""
    def read_state(task_ptr):
        state = ctypes.c_int32(0)
        hr = _com_vcall(
            task_ptr,
            8,
            ctypes.c_long,
            (ctypes.POINTER(ctypes.c_int32), ctypes.byref(state)),
        )
        if hr < 0:
            return None
        # StartupTaskState: 2 = Enabled, 4 = EnabledByPolicy
        return state.value in (2, 4)

    result = _with_msix_startup_task(read_state)
    return None if result is None else bool(result)


def _set_msix_startup_enabled(enabled):
    def apply_state(task_ptr):
        if not enabled:
            _com_vcall(task_ptr, 7, ctypes.c_long)  # IStartupTask::Disable
            state = ctypes.c_int32(0)
            hr = _com_vcall(
                task_ptr,
                8,
                ctypes.c_long,
                (ctypes.POINTER(ctypes.c_int32), ctypes.byref(state)),
            )  # IStartupTask::get_State
            return hr >= 0 and state.value in (2, 4)
        op = ctypes.c_void_p()
        hr = _com_vcall(
            task_ptr,
            6,
            ctypes.c_long,
            (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(op)),
        )  # IStartupTask::RequestEnableAsync
        if hr < 0 or not op.value:
            return False
        try:
            state = _winrt_wait_op(op.value, ctypes.c_int32)
            return state in (2, 4)
        finally:
            _com_release(op.value)

    result = _with_msix_startup_task(apply_state)
    return bool(result) if result is not None else _msix_startup_enabled()


def _cancel_rechecks():
    with _timers_lock:
        timers = list(_recheck_timers)
        _recheck_timers.clear()
    for timer in timers:
        timer.cancel()


def _schedule_let_go(card, delay=0.5):
    card = int(card)
    timer = threading.Timer(delay, _let_go, (card,))
    timer.daemon = True
    with _timers_lock:
        previous = _release_timers.get(card)
        _release_timers[card] = timer
    if previous is not None:
        previous.cancel()
    timer.start()


def _release_all_owners():
    with _timers_lock:
        pending = list(_release_timers.items())
        _release_timers.clear()
    for card, timer in pending:
        timer.cancel()
        ensure_tool_window(card)
        user32.SetWindowLongPtrW(ctypes.c_void_p(int(card)), GWLP_HWNDPARENT, 0)


def _on_foreground(_hook_handle, _event, hwnd, _obj, _child, _thread, _time):
    global _lifted
    if not hwnd:
        return
    root = user32.GetAncestor(hwnd, GA_ROOT) or hwnd
    root_id = int(root)
    with _cards_lock:
        if root_id in _cards:
            return
        cards = {card: dict(info) for card, info in _cards.items()}
    _lifted = False
    if _class_name(root_id) in ("Progman", "WorkerW"):
        _cancel_rechecks()
        for _layer, card in sorted((info["layer"], card) for card, info in cards.items()):
            _z(card, HWND_TOPMOST)
        # Lift any stuck card immediately (0 ms), then recheck briefly in case
        # Explorer pushes a card back under the desktop after the minimize/Win+D event.
        _lift_stuck_over_shell(root_id)
        with _timers_lock:
            for delay in _RECHECK_DELAYS:
                timer = threading.Timer(delay, _recheck_desktop, (root_id,))
                timer.daemon = True
                _recheck_timers.append(timer)
                timer.start()
        return
    _cancel_rechecks()
    _release_all_owners()
    for _layer, card in sorted(
        (info["layer"], card) for card, info in cards.items() if info["pinned"]
    ):
        _z(card, HWND_TOPMOST)
    for _layer, card in sorted(
        (info["layer"], card) for card, info in cards.items() if not info["pinned"]
    ):
        _z(card, HWND_NOTOPMOST)
    restack_desktop()


def _above(card, shell):
    """True when the card is above the shell window in the z-order."""
    window = user32.GetWindow(ctypes.c_void_p(int(card)), GW_HWNDNEXT)
    while window:
        if int(window) == int(shell):
            return True
        window = user32.GetWindow(window, GW_HWNDNEXT)
    return False


def _lift_stuck_over_shell(shell):
    """Lift any visible card still below `shell` by temporarily letting `shell` own it.

    Win+D and minimizing the last app can keep a card under the desktop where plain
    SetWindowPos is ignored. Owned windows stay above their owner, so a stuck card
    is owned by the shell window for one lift and let go 0.5 s later.
    """
    with _cards_lock:
        layers = sorted((info["layer"], card) for card, info in _cards.items())
    visible = [
        (layer, card)
        for layer, card in layers
        if user32.IsWindowVisible(ctypes.c_void_p(int(card)))
    ]
    stuck = [card for _layer, card in visible if not _above(card, shell)]
    for card in stuck:
        handle = ctypes.c_void_p(int(card))
        user32.SetWindowLongPtrW(handle, GWLP_HWNDPARENT, int(shell))
        _z(card, HWND_TOPMOST)
        _schedule_let_go(card, 0.5)
    if stuck:
        for _layer, card in visible:  # To Do above the calendar again (its shadow)
            _z(card, HWND_TOPMOST)


def _recheck_desktop(shell):
    """Follow-up check after the desktop came to the front (timer thread, Win32 only)."""
    front = user32.GetForegroundWindow()
    if not front or int(user32.GetAncestor(front, GA_ROOT) or front) != int(shell):
        return
    _lift_stuck_over_shell(shell)


def _let_go(card):
    card = int(card)
    with _timers_lock:
        _release_timers.pop(card, None)
    ensure_tool_window(card)
    user32.SetWindowLongPtrW(ctypes.c_void_p(card), GWLP_HWNDPARENT, 0)


def _raise_pinned():
    with _cards_lock:
        pinned = [(info["layer"], card) for card, info in _cards.items() if info["pinned"]]
    for _layer, card in sorted(pinned):
        _z(card, HWND_TOPMOST)


def _place_band(cards):
    """Place our windows above the shell. The last one placed is the lowest.

    cards are (layer, hwnd). The highest layer is placed first, then each lower
    card is inserted directly under it, so To Do stays above the calendar.
    """
    if not cards:
        return
    ordered = sorted(cards, key=lambda item: -item[0])
    shell = _highest_shell()
    if shell is None:
        for _layer, hwnd in reversed(ordered):
            _z(hwnd, HWND_TOP)
        return
    insert_after = _window_above(shell)
    for _layer, hwnd in ordered:
        _place_after(hwnd, insert_after)
        insert_after = int(hwnd)
    # If Windows left a visible card below the shell anyway, briefly own it by
    # the shell so it sits above the desktop (still under open apps) immediately.
    stuck = [
        hwnd
        for _layer, hwnd in ordered
        if user32.IsWindowVisible(ctypes.c_void_p(int(hwnd))) and not _above(hwnd, shell)
    ]
    if stuck:
        for hwnd in stuck:
            handle = ctypes.c_void_p(int(hwnd))
            user32.SetWindowLongPtrW(handle, GWLP_HWNDPARENT, int(shell))
        insert_after = _window_above(shell)
        for _layer, hwnd in ordered:
            _place_after(hwnd, insert_after)
            insert_after = int(hwnd)
        for hwnd in stuck:
            ensure_tool_window(hwnd)
            user32.SetWindowLongPtrW(ctypes.c_void_p(int(hwnd)), GWLP_HWNDPARENT, 0)


def _place_after(hwnd, insert_after):
    if insert_after:
        user32.SetWindowPos(
            ctypes.c_void_p(int(hwnd)),
            ctypes.c_void_p(int(insert_after)),
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
        )
    else:
        _z(hwnd, HWND_TOP)


def _window_above(shell):
    insert_after = user32.GetWindow(ctypes.c_void_p(int(shell)), GW_HWNDPREV)
    ours = _our_hwnds()
    while insert_after and int(insert_after) in ours:
        insert_after = user32.GetWindow(insert_after, GW_HWNDPREV)
    return int(insert_after) if insert_after else 0


def _highest_shell():
    found = []

    def visit(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        if _class_name(hwnd) in ("Progman", "WorkerW"):
            found.append(int(hwnd))
            return False
        return True

    callback = _ENUMWND(visit)
    user32.EnumWindows(callback, 0)
    return found[0] if found else None


def _class_name(hwnd):
    buffer = ctypes.create_unicode_buffer(64)
    user32.GetClassNameW(ctypes.c_void_p(int(hwnd)), buffer, 64)
    return buffer.value


def _our_hwnds():
    with _cards_lock:
        return set(_cards)


def _z(hwnd, insert_after):
    user32.SetWindowPos(
        ctypes.c_void_p(int(hwnd)),
        ctypes.c_void_p(int(insert_after)),
        0,
        0,
        0,
        0,
        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
    )


def _blob(data):
    """A DATA_BLOB that points at `data`. The buffer must stay alive for the call."""
    buffer = ctypes.create_string_buffer(data)
    blob = _DataBlob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    return blob, buffer


def protect(data):
    """DPAPI-encrypt bytes for the current user. The cipher is not a secret by itself."""
    if not isinstance(data, bytes):
        raise TypeError("data")
    source, _holder = _blob(data)
    out = _DataBlob()
    ok = crypt32.CryptProtectData(
        ctypes.byref(source),
        None,
        None,
        None,
        None,
        CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out),
    )
    if not ok:
        raise OSError(ctypes.get_last_error(), "CryptProtectData")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(out.pbData, ctypes.c_void_p))


def unprotect(data):
    """Reverse `protect`. Raises OSError when the blob is not ours."""
    if not isinstance(data, bytes):
        raise TypeError("data")
    source, _holder = _blob(data)
    out = _DataBlob()
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(source),
        None,
        None,
        None,
        None,
        CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out),
    )
    if not ok:
        raise OSError(ctypes.get_last_error(), "CryptUnprotectData")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(out.pbData, ctypes.c_void_p))


def set_thread_eco_qos():
    """Opt the current background thread into Windows 11 Efficiency Mode (EcoQoS)."""
    if not hasattr(kernel32, "SetThreadInformation"):
        return False
    state = _ThreadPowerThrottlingState(
        _THREAD_POWER_THROTTLING_VERSION,
        _THREAD_POWER_THROTTLING_EXECUTION_SPEED,
        _THREAD_POWER_THROTTLING_EXECUTION_SPEED,
    )
    return bool(
        kernel32.SetThreadInformation(
            kernel32.GetCurrentThread(),
            _THREAD_POWER_THROTTLING,
            ctypes.byref(state),
            ctypes.sizeof(state),
        )
    )


def trim_working_set():
    """Ask Windows once to page out cold startup-only pages (best effort)."""
    sentinel = ctypes.c_size_t(-1).value
    return bool(
        kernel32.SetProcessWorkingSetSizeEx(
            kernel32.GetCurrentProcess(),
            sentinel,
            sentinel,
            0,
        )
    )


def _frame_changed(hwnd):
    user32.SetWindowPos(
        hwnd,
        None,
        0,
        0,
        0,
        0,
        SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED,
    )

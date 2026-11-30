"""The Windows Widgets board provider (Win+W), as a ctypes COM server.

The package manifest registers a COM class whose ClassId the Widgets host activates. While
the app runs, its class object answers. When it does not, COM starts the app headless
with --widget-provider.

The host calls IWidgetProvider on COM worker threads. Those callbacks only record what
changed, under a lock, and hand an event to the app through `on_event`; they never touch
Tk. One MTA thread ("desk-widgets") owns the COM registration and sends every update, and
it sleeps on a queue between them.

The provider and class factory are static objects that live as long as the process, so
AddRef and Release do not count. Interface ids and slot orders were read from
Microsoft.Windows.Widgets.winmd in Windows App Runtime 1.8 (8000.994.2142.0).
"""

import ctypes
import os
import re
import sys
import threading
from ctypes import wintypes
from queue import Queue

from deskwidgets import log, winapi
from deskwidgets.winapi import _GUID, _com_release, _com_vcall

S_OK = 0
E_FAIL = -2147467259  # 0x80004005
E_NOINTERFACE = -2147467262  # 0x80004002
E_POINTER = -2147467261  # 0x80004003
CLASS_E_NOAGGREGATION = -2147221232  # 0x80040110
RPC_E_CHANGED_MODE = 0x80010106
CLSCTX_LOCAL_SERVER = 0x4
REGCLS_MULTIPLEUSE = 1

SIZES = ("small", "medium", "large")
MAX_ID = 256
MAX_VERB = 32
MAX_DATA = 2048
MAX_WIDGETS = 32


def _iid_bytes(text):
    """The 16 in-memory bytes of a GUID written as text."""
    hexed = text.replace("-", "")
    d1 = int(hexed[0:8], 16).to_bytes(4, "little")
    d2 = int(hexed[8:12], 16).to_bytes(2, "little")
    d3 = int(hexed[12:16], 16).to_bytes(2, "little")
    return d1 + d2 + d3 + bytes.fromhex(hexed[16:32])


def _guid_struct(text):
    guid = _GUID()
    ctypes.memmove(ctypes.byref(guid), _iid_bytes(text), 16)
    return guid


IID_IUNKNOWN = _iid_bytes("00000000-0000-0000-c000-000000000046")
IID_ICLASSFACTORY = _iid_bytes("00000001-0000-0000-c000-000000000046")
IID_IINSPECTABLE = _iid_bytes("af86e2e0-b12d-4c6a-9c5a-d7aa65101e90")
IID_IAGILEOBJECT = _iid_bytes("94ea2b94-e9cc-49e0-c0ff-ee64ca8f5b90")
IID_IWIDGETPROVIDER = _iid_bytes("5c5774cc-72a0-452d-b9ed-075c0dd25eed")
_IID_WIDGET_MANAGER_STATICS = _guid_struct("7f233b06-28e5-5e2b-8c04-a4fa747c28c7")
_IID_UPDATE_OPTIONS_FACTORY = _guid_struct("e0e00af8-1d10-57a8-9419-3f568e854daa")
_PROVIDER_NAME = "Microsoft.Windows.Widgets.Providers.IWidgetProvider"
_WIDGET_MANAGER = "Microsoft.Windows.Widgets.Providers.WidgetManager"
_UPDATE_OPTIONS = "Microsoft.Windows.Widgets.Providers.WidgetUpdateRequestOptions"

# Slots past IInspectable's six (QueryInterface .. GetTrustLevel).
_CTX_ID, _CTX_DEFINITION, _CTX_SIZE, _CTX_ACTIVE = 6, 7, 8, 9
_ACTION_CONTEXT, _ACTION_VERB, _ACTION_DATA = 6, 7, 8
_CHANGED_CONTEXT = 6
_INFO_CONTEXT = 6
_MANAGER_DEFAULT = 6
_MANAGER_UPDATE, _MANAGER_INFO, _MANAGER_INFOS = 6, 8, 9
_OPTIONS_CREATE = 6
_OPTIONS_TEMPLATE, _OPTIONS_DATA = 8, 10

_HRESULT = ctypes.c_long
_QI = ctypes.WINFUNCTYPE(_HRESULT, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))
_REF = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)
_GET_IIDS = ctypes.WINFUNCTYPE(
    _HRESULT, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_void_p)
)
_GET_NAME = ctypes.WINFUNCTYPE(_HRESULT, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))
_GET_TRUST = ctypes.WINFUNCTYPE(_HRESULT, ctypes.c_void_p, ctypes.POINTER(ctypes.c_int))
_ONE_ARG = ctypes.WINFUNCTYPE(_HRESULT, ctypes.c_void_p, ctypes.c_void_p)
_TWO_ARGS = ctypes.WINFUNCTYPE(_HRESULT, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
_CREATE = ctypes.WINFUNCTYPE(
    _HRESULT, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)
)
_LOCK = ctypes.WINFUNCTYPE(_HRESULT, ctypes.c_void_p, wintypes.BOOL)


class _ProviderVtbl(ctypes.Structure):
    _fields_ = (
        ("QueryInterface", _QI),
        ("AddRef", _REF),
        ("Release", _REF),
        ("GetIids", _GET_IIDS),
        ("GetRuntimeClassName", _GET_NAME),
        ("GetTrustLevel", _GET_TRUST),
        ("CreateWidget", _ONE_ARG),
        ("DeleteWidget", _TWO_ARGS),
        ("OnActionInvoked", _ONE_ARG),
        ("OnWidgetContextChanged", _ONE_ARG),
        ("Activate", _ONE_ARG),
        ("Deactivate", _ONE_ARG),
    )


class _FactoryVtbl(ctypes.Structure):
    _fields_ = (
        ("QueryInterface", _QI),
        ("AddRef", _REF),
        ("Release", _REF),
        ("CreateInstance", _CREATE),
        ("LockServer", _LOCK),
    )


class _ProviderObject(ctypes.Structure):
    _fields_ = (("vtbl", ctypes.POINTER(_ProviderVtbl)),)


class _FactoryObject(ctypes.Structure):
    _fields_ = (("vtbl", ctypes.POINTER(_FactoryVtbl)),)


_combase = ctypes.WinDLL("combase", use_last_error=True)
_ole32 = ctypes.WinDLL("ole32", use_last_error=True)


def _bind():
    c = _combase
    c.RoInitialize.argtypes = [ctypes.c_int]
    c.RoInitialize.restype = _HRESULT
    c.WindowsCreateString.argtypes = [wintypes.LPCWSTR, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)]
    c.WindowsCreateString.restype = _HRESULT
    c.WindowsDeleteString.argtypes = [ctypes.c_void_p]
    c.WindowsDeleteString.restype = _HRESULT
    c.WindowsGetStringRawBuffer.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
    c.WindowsGetStringRawBuffer.restype = ctypes.c_void_p
    c.RoGetActivationFactory.argtypes = [ctypes.c_void_p, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)]
    c.RoGetActivationFactory.restype = _HRESULT
    o = _ole32
    o.CoRegisterClassObject.argtypes = [
        ctypes.POINTER(_GUID), ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)
    ]
    o.CoRegisterClassObject.restype = _HRESULT
    o.CoRevokeClassObject.argtypes = [wintypes.DWORD]
    o.CoRevokeClassObject.restype = _HRESULT
    o.CoTaskMemAlloc.argtypes = [ctypes.c_size_t]
    o.CoTaskMemAlloc.restype = ctypes.c_void_p
    o.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    o.CoTaskMemFree.restype = None


_bind()


def _hstring(text):
    """A new HSTRING. The caller deletes it. Lengths are UTF-16 code units."""
    out = ctypes.c_void_p()
    units = len(text.encode("utf-16-le", "surrogatepass")) // 2
    if _combase.WindowsCreateString(text, units, ctypes.byref(out)) < 0:
        raise OSError("WindowsCreateString")
    return out


def _read_hstring(handle, limit):
    """The text of an HSTRING we do not own, or None when it is longer than `limit`."""
    if not handle:
        return ""
    length = ctypes.c_uint32(0)
    raw = _combase.WindowsGetStringRawBuffer(handle, ctypes.byref(length))
    if length.value > limit:
        return None
    if not raw or not length.value:
        return ""
    return ctypes.wstring_at(raw, length.value)


def _get_hstring(ptr, slot, limit):
    """Call a property getter that returns an HSTRING; we own and delete the result."""
    out = ctypes.c_void_p()
    if _com_vcall(ptr, slot, _HRESULT, (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(out))) < 0:
        return None
    try:
        return _read_hstring(out.value, limit)
    finally:
        if out.value:
            _combase.WindowsDeleteString(out)


def _get_object(ptr, slot):
    out = ctypes.c_void_p()
    if _com_vcall(ptr, slot, _HRESULT, (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(out))) < 0:
        return None
    return out.value


def _read_context(ctx):
    """(id, definition id, size name, active) from an IWidgetContext, or None."""
    if not ctx:
        return None
    widget_id = _get_hstring(ctx, _CTX_ID, MAX_ID)
    definition = _get_hstring(ctx, _CTX_DEFINITION, MAX_ID)
    size = ctypes.c_int32(-1)
    active = ctypes.c_ubyte(0)
    if _com_vcall(ctx, _CTX_SIZE, _HRESULT, (ctypes.POINTER(ctypes.c_int32), ctypes.byref(size))) < 0:
        return None
    if _com_vcall(ctx, _CTX_ACTIVE, _HRESULT, (ctypes.POINTER(ctypes.c_ubyte), ctypes.byref(active))) < 0:
        return None
    if not widget_id or not definition or not 0 <= size.value < len(SIZES):
        return None
    return widget_id, definition, SIZES[size.value], bool(active.value)


class Widget:
    """One pinned widget as the host described it."""

    __slots__ = ("id", "kind", "size", "active")

    def __init__(self, widget_id, kind, size, active):
        self.id = widget_id
        self.kind = kind
        self.size = size
        self.active = active


class Host:
    """Widget registry plus the COM objects. One per process."""

    def __init__(self, clsid, kinds, on_event):
        self._clsid = _guid_struct(clsid)
        self._kinds = frozenset(kinds)
        self._on_event = on_event
        self._lock = threading.Lock()
        self._widgets = {}
        self._pending = {}
        self._queue = Queue()
        self._thread = None
        self._cookie = wintypes.DWORD(0)
        self._manager = None
        self._options = None
        self.failed = False
        # Callbacks and vtables must outlive every COM call, so they hang off the host.
        self._provider_vtbl = _ProviderVtbl(
            _QI(self._provider_qi),
            _REF(lambda _this: 2),
            _REF(lambda _this: 1),
            _GET_IIDS(self._get_iids),
            _GET_NAME(self._get_name),
            _GET_TRUST(self._get_trust),
            _ONE_ARG(self._guard(self._create_widget)),
            _TWO_ARGS(self._guard(self._delete_widget)),
            _ONE_ARG(self._guard(self._action)),
            _ONE_ARG(self._guard(self._context_changed)),
            _ONE_ARG(self._guard(self._activate)),
            _ONE_ARG(self._guard(self._deactivate)),
        )
        self._factory_vtbl = _FactoryVtbl(
            _QI(self._factory_qi),
            _REF(lambda _this: 2),
            _REF(lambda _this: 1),
            _CREATE(self._create_instance),
            _LOCK(lambda _this, _lock: S_OK),
        )
        self._provider = _ProviderObject(ctypes.pointer(self._provider_vtbl))
        self._factory = _FactoryObject(ctypes.pointer(self._factory_vtbl))

    # ---- app side -------------------------------------------------------------------

    def start(self):
        """Register the class object on the widgets thread. Returns at once."""
        self._thread = threading.Thread(target=self._run, name="desk-widgets", daemon=True)
        self._thread.start()

    def widgets(self):
        """A copy of the registry: [Widget]."""
        with self._lock:
            return [Widget(w.id, w.kind, w.size, w.active) for w in self._widgets.values()]

    def any_active(self):
        with self._lock:
            return any(w.active for w in self._widgets.values())

    def stop(self, timeout=0.5):
        """Revoke the class object so COM stops handing this exiting process new work."""
        thread = self._thread
        if thread is None or not thread.is_alive():
            return
        self._queue.put(None)
        thread.join(timeout)

    def update(self, widget_id, template, data):
        """Queue new content for one widget. Only the latest content per widget is sent."""
        with self._lock:
            if widget_id not in self._widgets:
                return
            first = widget_id not in self._pending
            self._pending[widget_id] = (template, data)
        if first:
            self._queue.put(widget_id)

    # ---- widgets thread -------------------------------------------------------------

    def _run(self):
        winapi.set_thread_eco_qos()
        hr = _combase.RoInitialize(1)  # RO_INIT_MULTITHREADED
        if hr < 0 and (hr & 0xFFFFFFFF) != RPC_E_CHANGED_MODE:
            self._fail("widget_init")
            return
        try:
            self._manager = self._activate_manager()
            self._options = self._activation_factory(_UPDATE_OPTIONS, _IID_UPDATE_OPTIONS_FACTORY)
        except OSError:
            self._fail("widget_runtime")
            return
        hr = _ole32.CoRegisterClassObject(
            ctypes.byref(self._clsid),
            ctypes.addressof(self._factory),
            CLSCTX_LOCAL_SERVER,
            REGCLS_MULTIPLEUSE,
            ctypes.byref(self._cookie),
        )
        if hr < 0:
            self._fail("widget_register")
            return
        try:
            self._recover()
        except Exception as exc:
            log.record(log.error_kind(exc))
        while True:
            widget_id = self._queue.get()
            if widget_id is None:
                _ole32.CoRevokeClassObject(self._cookie)
                return
            with self._lock:
                content = self._pending.pop(widget_id, None)
                known = widget_id in self._widgets
            if content is None or not known:
                continue
            try:
                self._send(widget_id, *content)
            except Exception as exc:
                log.record(log.error_kind(exc))

    def _fail(self, kind):
        self.failed = True
        log.record(kind)

    def _activation_factory(self, class_name, iid):
        name = _hstring(class_name)
        factory = ctypes.c_void_p()
        try:
            hr = _combase.RoGetActivationFactory(name, ctypes.byref(iid), ctypes.byref(factory))
        finally:
            _combase.WindowsDeleteString(name)
        if hr < 0 or not factory.value:
            raise OSError("RoGetActivationFactory")
        return factory.value

    def _activate_manager(self):
        statics = self._activation_factory(_WIDGET_MANAGER, _IID_WIDGET_MANAGER_STATICS)
        try:
            manager = _get_object(statics, _MANAGER_DEFAULT)
        finally:
            _com_release(statics)
        if not manager:
            raise OSError("WidgetManager.GetDefault")
        return manager

    def _recover(self):
        """Widgets pinned before this process started. The host may not re-create them."""
        count = ctypes.c_uint32(0)
        array = ctypes.c_void_p()
        hr = _com_vcall(
            self._manager,
            _MANAGER_INFOS,
            _HRESULT,
            (ctypes.POINTER(ctypes.c_uint32), ctypes.byref(count)),
            (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(array)),
        )
        if hr < 0 or not array.value:
            return
        infos = ctypes.cast(array, ctypes.POINTER(ctypes.c_void_p))
        found = []
        try:
            for index in range(count.value):
                info = infos[index]
                if not info:
                    continue
                if index >= MAX_WIDGETS * 4:
                    _com_release(info)  # release every element, read only a sane number
                    continue
                try:
                    ctx = _get_object(info, _INFO_CONTEXT)
                    try:
                        described = _read_context(ctx)
                    finally:
                        _com_release(ctx)
                finally:
                    _com_release(info)
                if described is not None:
                    found.append(described)
        finally:
            _ole32.CoTaskMemFree(array)
        for widget_id, kind, size, active in found:
            if self._remember(widget_id, kind, size, active):
                self._emit("recover", widget_id)

    def _known_to_host(self, widget_id):
        """True when the Widgets platform itself has this widget (not a forged id)."""
        if not self._manager:
            return False
        name = _hstring(widget_id)
        info = ctypes.c_void_p()
        try:
            hr = _com_vcall(
                self._manager,
                _MANAGER_INFO,
                _HRESULT,
                (ctypes.c_void_p, name),
                (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(info)),
            )
        finally:
            _combase.WindowsDeleteString(name)
        _com_release(info.value)
        return hr >= 0 and bool(info.value)

    def _send(self, widget_id, template, data):
        name = _hstring(widget_id)
        options = ctypes.c_void_p()
        strings = []
        try:
            if _com_vcall(
                self._options,
                _OPTIONS_CREATE,
                _HRESULT,
                (ctypes.c_void_p, name),
                (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(options)),
            ) < 0 or not options.value:
                raise OSError("WidgetUpdateRequestOptions")
            for slot, text in ((_OPTIONS_TEMPLATE, template), (_OPTIONS_DATA, data)):
                value = _hstring(text)
                strings.append(value)
                if _com_vcall(options.value, slot, _HRESULT, (ctypes.c_void_p, value)) < 0:
                    raise OSError("WidgetUpdateRequestOptions.put")
            hr = _com_vcall(self._manager, _MANAGER_UPDATE, _HRESULT, (ctypes.c_void_p, options.value))
            if hr < 0:
                log.record("widget_update")
        finally:
            _com_release(options.value)
            for value in strings:
                _combase.WindowsDeleteString(value)
            _combase.WindowsDeleteString(name)

    # ---- registry -------------------------------------------------------------------

    def _remember(self, widget_id, kind, size, active, check_host=False):
        """Add or update a widget. COM callbacks pass check_host: a new id is accepted only
        when the Widgets platform itself has it, so a forged context can't take a slot."""
        if kind not in self._kinds:
            return False
        with self._lock:
            new = widget_id not in self._widgets
        if new and check_host and not self._known_to_host(widget_id):
            log.record("widget_unknown")
            return False
        with self._lock:
            known = self._widgets.get(widget_id)
            if known is None:
                if len(self._widgets) >= MAX_WIDGETS:
                    return False
                self._widgets[widget_id] = Widget(widget_id, kind, size, active)
                return True
            known.size = size
            known.active = active
            return True

    def _emit(self, kind, widget_id, verb=None, data=None):
        try:
            self._on_event(kind, widget_id, verb, data)
        except Exception as exc:
            log.record(log.error_kind(exc))

    # ---- COM callbacks (RPC threads) ------------------------------------------------

    @staticmethod
    def _guard(fn):
        def call(this, *args):
            try:
                return fn(*args)
            except Exception as exc:
                log.record(log.error_kind(exc))
                return E_FAIL

        return call

    def _provider_qi(self, this, riid, ppv):
        if not ppv:
            return E_POINTER
        iid = ctypes.string_at(riid, 16) if riid else b""
        if iid in (IID_IUNKNOWN, IID_IINSPECTABLE, IID_IWIDGETPROVIDER, IID_IAGILEOBJECT):
            ppv[0] = ctypes.addressof(self._provider)
            return S_OK
        ppv[0] = None
        return E_NOINTERFACE

    def _factory_qi(self, this, riid, ppv):
        if not ppv:
            return E_POINTER
        iid = ctypes.string_at(riid, 16) if riid else b""
        if iid in (IID_IUNKNOWN, IID_ICLASSFACTORY, IID_IAGILEOBJECT):
            ppv[0] = ctypes.addressof(self._factory)
            return S_OK
        ppv[0] = None
        return E_NOINTERFACE

    def _create_instance(self, this, outer, riid, ppv):
        if not ppv:
            return E_POINTER
        ppv[0] = None
        if outer:
            return CLASS_E_NOAGGREGATION
        return self._provider_qi(None, riid, ppv)

    @staticmethod
    def _get_iids(this, count, iids):
        if not count or not iids:
            return E_POINTER
        block = _ole32.CoTaskMemAlloc(16)
        if not block:
            count[0] = 0
            iids[0] = None
            return -2147024882  # E_OUTOFMEMORY
        ctypes.memmove(block, IID_IWIDGETPROVIDER, 16)
        count[0] = 1
        iids[0] = block
        return S_OK

    @staticmethod
    def _get_name(this, name):
        if not name:
            return E_POINTER
        # Like C++/WinRT: an object that is no runtime class names its first interface.
        # The metadata marshaler resolves this name, so it must not be empty.
        try:
            name[0] = _hstring(_PROVIDER_NAME).value
        except OSError:
            name[0] = None
            return -2147024882  # E_OUTOFMEMORY
        return S_OK

    @staticmethod
    def _get_trust(this, level):
        if not level:
            return E_POINTER
        level[0] = 0  # BaseTrust
        return S_OK

    def _create_widget(self, ctx):
        described = _read_context(ctx)
        if described is None:
            return E_FAIL
        widget_id, kind, size, _active = described
        # A new widget is on screen: the host shows it right after creating it.
        if self._remember(widget_id, kind, size, True, check_host=True):
            self._emit("create", widget_id)
        return S_OK

    def _delete_widget(self, id_handle, _state_handle):
        widget_id = _read_hstring(id_handle, MAX_ID)
        if widget_id:
            with self._lock:
                known = self._widgets.pop(widget_id, None)
                self._pending.pop(widget_id, None)
            if known is not None:
                self._emit("delete", widget_id)
        return S_OK

    def _action(self, args):
        if not args:
            return E_POINTER
        ctx = _get_object(args, _ACTION_CONTEXT)
        try:
            described = _read_context(ctx)
        finally:
            _com_release(ctx)
        if described is None:
            return S_OK
        widget_id = described[0]
        with self._lock:
            if widget_id not in self._widgets:
                return S_OK
        if not self._known_to_host(widget_id):
            log.record("widget_unknown")
            return S_OK
        verb = _get_hstring(args, _ACTION_VERB, MAX_VERB)
        data = _get_hstring(args, _ACTION_DATA, MAX_DATA)
        if verb and data is not None:
            self._emit("action", widget_id, verb, data)
        return S_OK

    def _context_changed(self, args):
        if not args:
            return E_POINTER
        ctx = _get_object(args, _CHANGED_CONTEXT)
        try:
            described = _read_context(ctx)
        finally:
            _com_release(ctx)
        if described is not None:
            widget_id, kind, size, active = described
            if self._remember(widget_id, kind, size, active, check_host=True):
                self._emit("resize", widget_id)
        return S_OK

    def _activate(self, ctx):
        described = _read_context(ctx)
        if described is None:
            return E_FAIL
        widget_id, kind, size, _active = described
        if self._remember(widget_id, kind, size, True, check_host=True):
            self._emit("activate", widget_id)
        return S_OK

    def _deactivate(self, id_handle):
        widget_id = _read_hstring(id_handle, MAX_ID)
        if widget_id:
            with self._lock:
                known = self._widgets.get(widget_id)
                if known is not None:
                    known.active = False
            if known is not None:
                self._emit("deactivate", widget_id)
        return S_OK


_CLASS_ID = re.compile(r'<com:Class\s+Id="([0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12})"')


def package_class_id():
    """The provider ClassId from the installed package manifest, or None.

    The manifest is the one place the id is written, so the Store and dev builds (which
    use different ids) can never disagree with the code.
    """
    root = os.path.dirname(os.path.dirname(os.path.abspath(sys.executable)))
    try:
        with open(os.path.join(root, "AppxManifest.xml"), encoding="utf-8") as handle:
            text = handle.read(256 * 1024)
    except OSError:
        return None
    found = _CLASS_ID.findall(text)
    return found[0] if len(found) == 1 else None


def start(kinds, on_event):
    """Start the provider when running packaged. Returns the Host, or None."""
    if not winapi.is_packaged():
        return None
    clsid = package_class_id()
    if clsid is None:
        log.record("widget_clsid")
        return None
    host = Host(clsid, kinds, on_event)
    host.start()
    return host

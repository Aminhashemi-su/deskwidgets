"""The ctypes COM objects behind the Widgets board, called through their vtables. No COM registration."""

import ctypes
import os
import re
import unittest

from deskwidgets import widgethost as wh
from deskwidgets import widgetview as wv
from deskwidgets.winapi import _GUID

HRESULT = ctypes.c_long
QI = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))
ONE = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, ctypes.c_void_p)
TWO = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
IIDS = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_void_p))
NAME = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))
CREATE = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))


def _slot(obj, index, proto):
    vtable = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    return proto(vtable[index])


class HostTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.host = wh.Host(
            "12345678-1234-1234-1234-123456789abc", wv.KINDS, lambda *event: self.events.append(event)
        )
        self.provider = ctypes.addressof(self.host._provider)
        self.factory = ctypes.addressof(self.host._factory)

    def _qi(self, obj, iid_bytes):
        iid = ctypes.create_string_buffer(iid_bytes, 16)
        out = ctypes.c_void_p()
        hr = _slot(obj, 0, QI)(obj, ctypes.addressof(iid), ctypes.byref(out))
        return hr, out.value

    def test_query_interface(self):
        for iid in (wh.IID_IUNKNOWN, wh.IID_IINSPECTABLE, wh.IID_IWIDGETPROVIDER, wh.IID_IAGILEOBJECT):
            self.assertEqual(self._qi(self.provider, iid), (wh.S_OK, self.provider))
        self.assertEqual(self._qi(self.provider, os.urandom(16)), (wh.E_NOINTERFACE, None))
        self.assertEqual(_slot(self.provider, 0, QI)(self.provider, None, None), wh.E_POINTER)
        self.assertEqual(self._qi(self.factory, wh.IID_ICLASSFACTORY), (wh.S_OK, self.factory))
        self.assertEqual(self._qi(self.factory, wh.IID_IWIDGETPROVIDER)[0], wh.E_NOINTERFACE)

    def test_class_factory_refuses_aggregation(self):
        iid = ctypes.create_string_buffer(wh.IID_IWIDGETPROVIDER, 16)
        out = ctypes.c_void_p()
        create = _slot(self.factory, 3, CREATE)
        self.assertEqual(create(self.factory, 0x1234, ctypes.addressof(iid), ctypes.byref(out)), wh.CLASS_E_NOAGGREGATION)
        self.assertIsNone(out.value)
        self.assertEqual(create(self.factory, None, ctypes.addressof(iid), ctypes.byref(out)), wh.S_OK)
        self.assertEqual(out.value, self.provider)

    def test_inspectable_methods(self):
        count, block = ctypes.c_uint32(), ctypes.c_void_p()
        self.assertEqual(_slot(self.provider, 3, IIDS)(self.provider, ctypes.byref(count), ctypes.byref(block)), 0)
        self.assertEqual(count.value, 1)
        self.assertEqual(ctypes.string_at(block, 16), wh.IID_IWIDGETPROVIDER)
        wh._ole32.CoTaskMemFree(block)
        name = ctypes.c_void_p()
        self.assertEqual(_slot(self.provider, 4, NAME)(self.provider, ctypes.byref(name)), 0)
        self.assertEqual(wh._read_hstring(name.value, 256), wh._PROVIDER_NAME)
        wh._combase.WindowsDeleteString(name)

    def test_null_arguments_fail_quietly(self):
        for index in (6, 8, 9, 10, 11):
            self.assertLessEqual(_slot(self.provider, index, ONE)(self.provider, None), wh.S_OK + 0)
        self.assertEqual(_slot(self.provider, 7, TWO)(self.provider, None, None), wh.S_OK)
        self.assertEqual(self.events, [])

    def test_unknown_ids_emit_nothing(self):
        name = wh._hstring("nobody")
        try:
            _slot(self.provider, 11, ONE)(self.provider, name)  # Deactivate
            _slot(self.provider, 7, TWO)(self.provider, name, None)  # DeleteWidget
        finally:
            wh._combase.WindowsDeleteString(name)
        self.assertEqual(self.events, [])

    def test_registry_caps_and_update_coalesces(self):
        for index in range(wh.MAX_WIDGETS + 5):
            self.host._remember(f"w{index}", "todo", "medium", True)
        self.assertEqual(len(self.host.widgets()), wh.MAX_WIDGETS)
        self.assertFalse(self.host._remember("x", "weather", "small", True))
        for index in range(5):
            self.host.update("w0", "T", f"D{index}")
        self.host.update("missing", "T", "D")
        self.assertEqual(self.host._queue.qsize(), 1)
        self.assertEqual(self.host._pending["w0"][1], "D4")

    def test_hstring_survives_surrogates(self):
        name = wh._hstring("a" + chr(0xD83D))
        wh._combase.WindowsDeleteString(name)


class ManifestTests(unittest.TestCase):
    def test_class_id_matches_activation_and_proxy_stub(self):
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "packaging", "msix", "AppxManifest.xml")
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        classes = wh._CLASS_ID.findall(text)
        self.assertEqual(len(classes), 1)
        self.assertIn(f'<CreateInstance ClassId="{classes[0]}"', text)
        self.assertIn('InterfaceId="5C5774CC-72A0-452D-B9ED-075C0DD25EED"', text)
        self.assertIn('Arguments="-B -I -m deskwidgets --widget-provider"', text)
        definitions = re.findall(r'<Definition\s+Id="([a-z]+)"', text)
        self.assertEqual(tuple(definitions), wv.KINDS)


if __name__ == "__main__":
    unittest.main()

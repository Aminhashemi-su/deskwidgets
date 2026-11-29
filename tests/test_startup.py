"""The Start with Windows command. The real Run key is not touched."""

import unittest
from unittest import mock

import winreg

from deskwidgets import winapi


class StartupCommandTests(unittest.TestCase):
    def setUp(self):
        winapi.forget_startup_state()

    def tearDown(self):
        winapi.forget_startup_state()

    def test_the_command_quotes_pythonw_and_run_pyw(self):
        command = winapi.app_command()
        self.assertTrue(command.startswith('"'))
        self.assertIn(".venv\\Scripts\\pythonw.exe", command)
        # --startup keeps the login launch quiet (no focus steal, hidden cards stay hidden).
        self.assertTrue(command.endswith('run.pyw" --startup'))
        self.assertEqual(command.count('"'), 4)

    def test_on_writes_the_value_and_off_deletes_it(self):
        saved = {}

        class Key:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

        def open_key(*_args, **_kwargs):
            return Key()

        def query(_key, name):
            if name not in saved:
                raise FileNotFoundError(name)
            return saved[name], winreg.REG_SZ

        def set_value(_key, name, _reserved, _kind, value):
            saved[name] = value

        def delete(_key, name):
            saved.pop(name, None)

        command = '"D:\\repo\\.venv\\Scripts\\pythonw.exe" "D:\\repo\\run.pyw"'
        with mock.patch.object(winapi, "app_command", return_value=command):
            with mock.patch.multiple(
                winapi.winreg,
                OpenKey=open_key,
                CreateKey=open_key,
                QueryValueEx=query,
                SetValueEx=set_value,
                DeleteValue=delete,
            ):
                self.assertFalse(winapi.starts_with_windows())
                winapi.set_starts_with_windows(True)
                self.assertEqual(saved.get("DeskLiteWidgets"), command)
                self.assertTrue(winapi.starts_with_windows())
                winapi.set_starts_with_windows(False)
                self.assertNotIn("DeskLiteWidgets", saved)
                self.assertFalse(winapi.starts_with_windows())

    def test_unpackaged_process_reports_not_packaged(self):
        self.assertFalse(winapi.is_packaged())

    def test_packaged_skips_explicit_aumid_and_uses_msix_startup_task(self):
        with mock.patch.object(winapi, "is_packaged", return_value=True):
            with mock.patch.object(
                winapi.shell32, "SetCurrentProcessExplicitAppUserModelID"
            ) as set_aumid:
                self.assertEqual(winapi.set_app_user_model_id(), 0)
                set_aumid.assert_not_called()
            with mock.patch.object(winapi, "_msix_startup_state", return_value=True) as read_fn:
                self.assertTrue(winapi.starts_with_windows())
                self.assertTrue(winapi.starts_with_windows())  # cached: one WinRT round trip
                read_fn.assert_called_once()
            winapi.forget_startup_state()
            # A timed-out read (None) shows as off but is not cached, so the next menu asks again.
            with mock.patch.object(winapi, "_msix_startup_state", side_effect=[None, True]) as read_fn:
                self.assertFalse(winapi.starts_with_windows())
                self.assertTrue(winapi.starts_with_windows())
                self.assertEqual(read_fn.call_count, 2)
            with mock.patch.object(winapi, "_set_msix_startup_enabled", side_effect=[True, False]) as set_fn:
                self.assertTrue(winapi.set_starts_with_windows(True))
                self.assertFalse(winapi.set_starts_with_windows(False))
                self.assertEqual(set_fn.call_args_list, [mock.call(True), mock.call(False)])

    def test_msix_startup_helper_binds_combase_without_raising(self):
        # Exercises real combase.dll bindings (RoInitialize, WindowsCreateString,
        # RoGetActivationFactory) on a background MTA thread; unpackaged returns False.
        self.assertFalse(winapi._msix_startup_enabled())
        self.assertFalse(winapi._set_msix_startup_enabled(False))

    def test_msix_manifest_passes_isolated_flags_and_startup_flag(self):
        import os
        import xml.etree.ElementTree as ET

        manifest = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "packaging",
            "msix",
            "AppxManifest.xml",
        )
        root = ET.parse(manifest).getroot()
        ns = {
            "m": "http://schemas.microsoft.com/appx/manifest/foundation/windows10",
            "uap10": "http://schemas.microsoft.com/appx/manifest/uap/windows10/10",
            "desktop": "http://schemas.microsoft.com/appx/manifest/desktop/windows10",
        }
        app_el = root.find("m:Applications/m:Application", ns)
        ext_el = app_el.find("m:Extensions/desktop:Extension", ns)
        uap10_params = "{http://schemas.microsoft.com/appx/manifest/uap/windows10/10}Parameters"
        self.assertEqual(app_el.attrib[uap10_params], "-B -I -m deskwidgets")
        self.assertEqual(ext_el.attrib[uap10_params], "-B -I -m deskwidgets --startup")

    def test_interactive_start_raises_cards_while_background_startup_stays_quiet(self):
        from deskwidgets.app import App

        for bg, expected in ((False, [True]), (True, [])):
            app = App.__new__(App)
            app._background_launch = bg
            app._signed_out = True
            app._ready = False
            app._trim_after = None
            app.root = mock.Mock()
            app.root.after.return_value = "t1"
            raised = []
            app._raise_briefly = lambda focus=False, r=raised: r.append(focus)
            app.start()
            self.assertEqual(raised, expected)

    def test_show_cards_restores_both_cards_when_both_were_hidden(self):
        from deskwidgets.app import App

        app = App.__new__(App)
        app._calendar_shown = False
        app._todo_shown = False
        app._stacked = True
        app._signed_in = False
        app._origins = ((100, 100), (100, 350))
        app._sizes = ((320, 200), (320, 260))
        app._tray = mock.Mock(show_calendar=False, show_todo=False)
        app._calendar = mock.Mock()
        app._todo = mock.Mock()
        app._place_stacked_todo = mock.Mock()
        app._remember = mock.Mock()
        saved = []
        raised = []
        app._save = lambda: saved.append((app._calendar_shown, app._todo_shown))
        app._raise_briefly = lambda focus=False: raised.append(focus)

        app.show_cards()
        self.assertTrue(app._calendar_shown)
        self.assertTrue(app._todo_shown)
        self.assertTrue(app._tray.show_calendar)
        self.assertTrue(app._tray.show_todo)
        app._calendar.show_on_screen.assert_called_once_with((100, 100), (320, 200))
        app._todo.show_on_screen.assert_called_once_with((100, 350), (320, 260))
        self.assertEqual(saved, [(True, True)])
        self.assertEqual(raised, [True])

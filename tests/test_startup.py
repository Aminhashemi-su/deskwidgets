"""The Start with Windows command. The real Run key is not touched."""

import unittest
from unittest import mock

import winreg

from deskwidgets import winapi


class StartupCommandTests(unittest.TestCase):
    def test_the_command_quotes_pythonw_and_run_pyw(self):
        command = winapi.app_command()
        self.assertTrue(command.startswith('"'))
        self.assertIn(".venv\\Scripts\\pythonw.exe", command)
        self.assertTrue(command.endswith('run.pyw"'))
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
                self.assertEqual(saved.get("DeskWidgets"), command)
                self.assertTrue(winapi.starts_with_windows())
                winapi.set_starts_with_windows(False)
                self.assertNotIn("DeskWidgets", saved)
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
            with mock.patch.object(winapi, "_msix_startup_enabled", return_value=True) as read_fn:
                self.assertTrue(winapi.starts_with_windows())
                read_fn.assert_called_once()
            with mock.patch.object(winapi, "_set_msix_startup_enabled", side_effect=[True, False]) as set_fn:
                self.assertTrue(winapi.set_starts_with_windows(True))
                self.assertFalse(winapi.set_starts_with_windows(False))
                self.assertEqual(set_fn.call_args_list, [mock.call(True), mock.call(False)])

    def test_msix_startup_helper_binds_combase_without_raising(self):
        # Exercises real combase.dll bindings (RoInitialize, WindowsCreateString,
        # RoGetActivationFactory) on a background MTA thread; unpackaged returns False.
        self.assertFalse(winapi._msix_startup_enabled())
        self.assertFalse(winapi._set_msix_startup_enabled(False))

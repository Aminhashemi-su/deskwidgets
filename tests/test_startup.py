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

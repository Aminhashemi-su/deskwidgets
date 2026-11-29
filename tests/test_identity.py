"""The Store edition must not share runtime identity with the original DeskWidgets app."""

import os
import unittest
from unittest import mock

from deskwidgets import config, googlecal, log, state, tray, winapi

_ORIGINAL = "DeskWidgets"


class IdentityTests(unittest.TestCase):
    def test_data_files_live_in_their_own_folder(self):
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": r"C:\Users\x\AppData\Local"}):
            for path in (state.path(), log.path(), googlecal.folder()):
                parts = os.path.normpath(path).split(os.sep)
                self.assertIn(config.APP_NAME, parts, path)
                self.assertNotIn(_ORIGINAL, parts, path)

    def test_instance_lock_and_autostart_names_differ_from_original(self):
        self.assertEqual(winapi.MUTEX_NAME, "Local\DeskLiteWidgets.Instance")
        self.assertEqual(winapi.EVENT_NAME, "Local\DeskLiteWidgets.Show")
        self.assertEqual(winapi._RUN_VALUE, "DeskLiteWidgets")
        self.assertNotEqual(winapi.APP_USER_MODEL_ID, "Amin.DeskWidgets")
        self.assertEqual(tray._TIP, "Desk Lite Widgets")


if __name__ == "__main__":
    unittest.main()

"""The worker queue keeps running after a failing callback, and errors are logged with a location only."""

import os
import tempfile
import unittest
from unittest import mock

from deskwidgets import log, model
from deskwidgets.worker import Worker


class _Logged(unittest.TestCase):
    def setUp(self):
        self._folder = tempfile.TemporaryDirectory()
        self.log_file = os.path.join(self._folder.name, "log.txt")
        patcher = mock.patch("deskwidgets.log.path", return_value=self.log_file)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self._folder.cleanup)

    def lines(self):
        if not os.path.exists(self.log_file):
            return []
        with open(self.log_file, encoding="utf-8") as handle:
            return [line.split(" ", 1)[1].strip() for line in handle]


class DrainTests(_Logged):
    def test_failing_callback_does_not_stop_later_callbacks(self):
        pending = []
        worker = Worker(lambda _ms, fn: pending.append(fn))

        def run():
            while pending:
                pending.pop(0)()

        def bad(_value, _error):
            raise TypeError("secret subject text")

        ran = []
        worker.post(bad)
        run()
        worker.post(lambda _v, _e: ran.append("tray"))
        run()
        worker.post(lambda _v, _e: ran.append("refresh"))
        run()
        self.assertEqual(ran, ["tray", "refresh"])
        self.assertEqual(self.lines(), ["TypeError"])

    def test_failing_callback_mid_batch_keeps_draining(self):
        pending = []
        worker = Worker(lambda _ms, fn: pending.append(fn))
        ran = []
        worker.post(lambda _v, _e: ran.append(1))
        worker.post(lambda _v, _e: 1 / 0)
        worker.post(lambda _v, _e: ran.append(3))
        while pending:
            pending.pop(0)()
        self.assertEqual(ran, [1, 3])

    def test_base_exception_passes_through_and_queue_restarts(self):
        pending = []
        worker = Worker(lambda _ms, fn: pending.append(fn))

        def stop(_value, _error):
            raise KeyboardInterrupt

        worker.post(stop)
        with self.assertRaises(KeyboardInterrupt):
            pending.pop(0)()
        ran = []
        worker.post(lambda _v, _e: ran.append("after"))
        while pending:
            pending.pop(0)()
        self.assertEqual(ran, ["after"])


class ErrorKindTests(_Logged):
    def test_location_is_innermost_package_line_without_message(self):
        try:
            model.Event.sort_key(None)
        except Exception as exc:
            kind = log.error_kind(exc)
        self.assertRegex(kind, r"^AttributeError_model_\d+$")
        self.assertTrue(log.safe_kind(kind))

    def test_drive_letter_case_does_not_matter(self):
        package = os.path.normcase(log._PACKAGE)
        other_case = package[0].swapcase() + package[1:]
        try:
            model.Event.sort_key(None)
        except Exception as exc:
            with mock.patch.object(log, "_PACKAGE", os.path.normcase(other_case)):
                kind = log.error_kind(exc)
        self.assertRegex(kind, r"^AttributeError_model_\d+$")

    def test_outside_package_gives_plain_type(self):
        try:
            raise ValueError("boom")
        except ValueError as exc:
            self.assertEqual(log.error_kind(exc), "ValueError")

    def test_long_type_name_still_fits(self):
        Long = type("A" * 60 + "Error", (Exception,), {})
        try:
            model.Event.sort_key(None)
        except Exception as exc:
            kind = log.error_kind(Long().with_traceback(exc.__traceback__))
        self.assertTrue(log.safe_kind(kind))
        self.assertRegex(kind, r"^A+_model_\d+$")


if __name__ == "__main__":
    unittest.main()

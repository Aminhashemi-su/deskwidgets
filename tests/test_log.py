"""The error log keeps types, status codes, and request ids. No network."""

import os
import tempfile
import unittest

from deskwidgets.log import record


class LogTests(unittest.TestCase):
    def test_a_line_is_status_and_request_id_only(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "log.txt")
            record("user@mail.com", file=path, now="2026-11-23T13:27:00")
            record(
                "http",
                status=503,
                request_id="secret.token",
                file=path,
                now="2026-11-23T13:27:01",
            )
            record(
                "http",
                status=401,
                request_id="aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
                file=path,
                now="2026-11-23T13:27:02",
            )
            record("ConnectionError", file=path, now="2026-11-23T13:27:03")
            record("google_auth", status=400, file=path, now="2026-11-23T13:27:04")
            record("google_connect", file=path, now="2026-11-23T13:27:05")
            with open(path, encoding="utf-8") as handle:
                text = handle.read()
        self.assertNotIn("@", text)
        self.assertNotIn("secret", text)
        self.assertNotIn("token", text)
        self.assertEqual(
            text,
            "2026-11-23T13:27:01 http 503\n"
            "2026-11-23T13:27:02 http 401 aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee\n"
            "2026-11-23T13:27:03 ConnectionError\n"
            "2026-11-23T13:27:04 google_auth 400\n"
            "2026-11-23T13:27:05 google_connect\n",
        )

    def test_the_log_rotates_into_one_older_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "log.txt")
            record("http", status=500, file=path, now="2026-11-23T13:27:00", limit=40)
            record("http", status=503, file=path, now="2026-11-23T13:28:00", limit=40)
            record("http", status=504, file=path, now="2026-11-23T13:29:00", limit=40)
            with open(path, encoding="utf-8") as handle:
                current = handle.read()
            with open(path + ".1", encoding="utf-8") as handle:
                previous = handle.read()
        self.assertIn("504", current)
        self.assertNotIn("500", current)
        self.assertTrue(previous.strip())
        self.assertNotIn("504", previous)

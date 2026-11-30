"""state.json load and the atomic save. No network."""

import json
import os
import tempfile
import unittest

from deskwidgets.state import State, load, save


class StateTests(unittest.TestCase):
    def test_missing_and_corrupt_files_mean_defaults(self):
        missing = load(os.path.join(tempfile.gettempdir(), "desk-missing-state.json"))
        self.assertEqual(missing.hidden_calendars, ())
        self.assertIsNone(missing.list_id)
        self.assertTrue(missing.stacked)
        self.assertIsNone(missing.calendar)
        self.assertTrue(missing.show_calendar)
        self.assertTrue(missing.show_todo)
        self.assertFalse(missing.signed_out)
        self.assertEqual(missing.layout, "upnext")
        self.assertTrue(missing.glass)
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "state.json")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("{")
            broken = load(path)
            self.assertIsNone(broken.list_id)
            self.assertTrue(broken.stacked)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("[]")
            self.assertTrue(load(path).stacked)

    def test_round_trip_keeps_ids_and_drops_the_temp_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "DeskWidgets", "state.json")
            save(
                path,
                State(
                    hidden_calendars=("cal-b", "cal-a", "cal-b"),
                    list_id="list-1",
                    stacked=False,
                    calendar=(10, 20),
                    todo=(10, 400),
                    show_calendar=False,
                    show_todo=True,
                ),
            )
            self.assertFalse(os.path.exists(path + ".tmp"))
            loaded = load(path)
            self.assertEqual(loaded.hidden_calendars, ("cal-b", "cal-a"))
            self.assertEqual(loaded.list_id, "list-1")
            self.assertFalse(loaded.stacked)
            self.assertEqual(loaded.calendar, (10, 20))
            self.assertEqual(loaded.todo, (10, 400))
            self.assertFalse(loaded.show_calendar)
            self.assertTrue(loaded.show_todo)
            self.assertFalse(loaded.signed_out)
            with open(path, encoding="utf-8") as handle:
                raw = json.load(handle)
            self.assertEqual(
                set(raw),
                {
                    "hidden_calendars",
                    "list_id",
                    "stacked",
                    "calendar",
                    "todo",
                    "show_calendar",
                    "show_todo",
                    "signed_out",
                    "layout",
                    "glass",
                    "task_order",
                    "account_id",
                    "account_lists",
                },
            )
            self.assertIsNone(raw["account_id"])
            self.assertEqual(raw["account_lists"], {})
            self.assertIs(raw["glass"], True)
            self.assertEqual(raw["layout"], "upnext")
            self.assertEqual(raw["task_order"], {})

    def test_task_order_round_trips_and_sanitizes_bad_entries(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "state.json")
            save(
                path,
                State(task_order={"L1": ("t2", "t1", "t2"), "": ("x",), "L2": ()}),
            )
            loaded = load(path)
            self.assertEqual(loaded.task_order, {"L1": ("t2", "t1")})
            with open(path, "w", encoding="utf-8") as handle:
                json.dump({"task_order": {"L1": ["a", 3, "", "a", "b"], "bad": "nope"}}, handle)
            self.assertEqual(load(path).task_order, {"L1": ("a", "b")})
            with open(path, "w", encoding="utf-8") as handle:
                json.dump({"task_order": ["not-a-dict"]}, handle)
            self.assertEqual(load(path).task_order, {})

    def test_active_account_and_per_account_lists_round_trip_and_sanitize(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "state.json")
            save(path, State(account_id="acc-1", account_lists={"acc-1": "L1", "acc-2": "L2"}))
            loaded = load(path)
            self.assertEqual(loaded.account_id, "acc-1")
            self.assertEqual(loaded.account_lists, {"acc-1": "L1", "acc-2": "L2"})
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(
                    {"account_id": 7, "account_lists": {"a": "", "": "L", "b": 3, "c": "L3"}}, handle
                )
            loaded = load(path)
            self.assertIsNone(loaded.account_id)
            self.assertEqual(loaded.account_lists, {"c": "L3"})
            with open(path, "w", encoding="utf-8") as handle:
                json.dump({"account_lists": ["nope"]}, handle)
            self.assertEqual(load(path).account_lists, {})

    def test_glass_round_trips_and_a_missing_or_bad_key_means_on(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "state.json")
            save(path, State(glass=False))
            self.assertFalse(load(path).glass)
            for raw in ({}, {"glass": "no"}, {"glass": 0}):
                with open(path, "w", encoding="utf-8") as handle:
                    json.dump(raw, handle)
                self.assertTrue(load(path).glass)

    def test_the_layout_round_trips_and_a_bad_one_means_up_next(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "state.json")
            save(path, State(layout="month"))
            self.assertEqual(load(path).layout, "month")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump({"layout": "agenda"}, handle)
            self.assertEqual(load(path).layout, "upnext")

    def test_a_bad_field_falls_back_without_dropping_the_rest(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "state.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(
                    {
                        "hidden_calendars": [1, "ok", ""],
                        "list_id": 5,
                        "stacked": "yes",
                        "calendar": ["x", 2],
                        "todo": [3],
                        "show_calendar": "no",
                        "show_todo": 0,
                    },
                    handle,
                )
            loaded = load(path)
            self.assertEqual(loaded.hidden_calendars, ("ok",))
            self.assertIsNone(loaded.list_id)
            self.assertTrue(loaded.stacked)
            self.assertIsNone(loaded.calendar)
            self.assertIsNone(loaded.todo)
            self.assertTrue(loaded.show_calendar)
            self.assertTrue(loaded.show_todo)

    def test_an_older_file_without_visibility_shows_both_cards(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "state.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(
                    {
                        "hidden_calendars": [],
                        "list_id": None,
                        "stacked": True,
                        "calendar": None,
                        "todo": None,
                    },
                    handle,
                )
            loaded = load(path)
            self.assertTrue(loaded.show_calendar)
            self.assertTrue(loaded.show_todo)

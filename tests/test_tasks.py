"""To Do due-date labels, timed reminders, ordering, and Graph parsing. No network."""

import tkinter as tk
import unittest
from datetime import date, datetime, timezone

from deskwidgets import sprites, theme
from deskwidgets.cards.todo_card import TodoCard
from deskwidgets.graph import Graph, parse_list, parse_task
from deskwidgets.model import Task, TaskList, apply_task_order, due_label, order_tasks, task_due_label


class DueLabelTests(unittest.TestCase):
    def test_today_tomorrow_weekday_and_later(self):
        today = date(2026, 11, 23)
        self.assertEqual(due_label(None, today), ("", False))
        self.assertEqual(due_label(today, today), ("Today", True))
        self.assertEqual(due_label(date(2026, 11, 22), today), ("22 Nov", True))
        self.assertEqual(due_label(date(2026, 11, 24), today), ("Tomorrow", False))
        self.assertEqual(due_label(date(2026, 11, 26), today), ("Thu", False))
        self.assertEqual(due_label(date(2026, 11, 29), today), ("Sun", False))
        self.assertEqual(due_label(date(2026, 11, 30), today), ("30 Nov", False))

    def test_task_due_label_formats_times_and_urgency(self):
        now = datetime(2026, 11, 24, 13, 0).astimezone()
        regular = Task("r", "Regular", None)
        self.assertEqual(task_due_label(regular, now), ("", False))

        today_2pm = Task("t1", "Call", date(2026, 11, 24), False, datetime(2026, 11, 24, 14, 0).astimezone())
        self.assertEqual(task_due_label(today_2pm, now), ("Today \u00b7 14:00", True))

        tomorrow_9am = Task("t2", "Prep", date(2026, 11, 25), False, datetime(2026, 11, 25, 9, 30).astimezone())
        self.assertEqual(task_due_label(tomorrow_9am, now), ("Tomorrow \u00b7 09:30", False))

        tomorrow_day = Task("t3", "Submit", date(2026, 11, 25))
        self.assertEqual(task_due_label(tomorrow_day, now), ("Tomorrow", False))

        remind_only = Task("t4", "Ping", None, False, datetime(2026, 11, 24, 11, 0).astimezone())
        self.assertEqual(task_due_label(remind_only, now), ("Today \u00b7 11:00", True))


class TaskOrderTests(unittest.TestCase):
    def test_time_sensitive_tasks_lead_soonest_first_then_regular_order(self):
        reg_a = Task("a", "Daily A", None)
        reg_b = Task("b", "Daily B", None)
        tomorrow = Task("tom", "Tomorrow", date(2026, 11, 25))
        today_day = Task("td", "Today anytime", date(2026, 11, 24))
        today_14 = Task("t14", "Today 14:00", date(2026, 11, 24), False, datetime(2026, 11, 24, 14, 0).astimezone())
        overdue = Task("old", "Overdue", date(2026, 11, 23))

        ordered = order_tasks([reg_a, tomorrow, reg_b, today_day, today_14, overdue])
        self.assertEqual(
            [task.id for task in ordered],
            ["old", "t14", "td", "tom", "a", "b"],
        )

    def test_apply_task_order_keeps_saved_order_prepends_new_and_ignores_stale(self):
        t1 = Task("t1", "First", None)
        t2 = Task("t2", "Second", None)
        t3 = Task("t3", "Third", None)
        t_new = Task("t4", "Brand new", None)

        self.assertEqual(
            [t.id for t in apply_task_order([t1, t2, t3], None)],
            ["t1", "t2", "t3"],
        )
        self.assertEqual(
            [t.id for t in apply_task_order([t1, t2, t3, t_new], ("stale", "t3", "t1", "t2"))],
            ["t4", "t3", "t1", "t2"],
        )


class ParseTaskTests(unittest.TestCase):
    def test_due_date_is_the_date_part_and_completed_rows_are_dropped(self):
        task = parse_task(
            {
                "id": "t1",
                "title": "Buy milk",
                "status": "notStarted",
                "dueDateTime": {
                    "dateTime": "2026-11-24T00:00:00.0000000",
                    "timeZone": "UTC",
                },
            }
        )
        self.assertEqual(task.id, "t1")
        self.assertEqual(task.title, "Buy milk")
        self.assertEqual(task.due, date(2026, 11, 24))
        self.assertFalse(task.important)
        urgent = parse_task({"id": "t3", "title": "Pay rent", "importance": "high"})
        self.assertTrue(urgent.important)
        self.assertFalse(parse_task({"id": "t4", "title": "Low", "importance": "low"}).important)
        self.assertIsNone(
            parse_task({"id": "t2", "title": "Done", "status": "completed"})
        )
        self.assertIsNone(parse_task({"title": "Missing id"}))

    def test_reminder_time_and_utc_local_due_dates_are_parsed(self):
        local_2pm = datetime(2026, 11, 24, 14, 0).astimezone()
        utc_2pm = local_2pm.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.0000000")
        task = parse_task(
            {
                "id": "r1",
                "title": "Demo",
                "status": "notStarted",
                "isReminderOn": True,
                "reminderDateTime": {"dateTime": utc_2pm, "timeZone": "UTC"},
            }
        )
        self.assertEqual(task.due, date(2026, 11, 24))
        self.assertEqual(task.remind_at, local_2pm)

        off = parse_task(
            {
                "id": "r2",
                "title": "Silent",
                "status": "notStarted",
                "isReminderOn": False,
                "reminderDateTime": {"dateTime": utc_2pm, "timeZone": "UTC"},
            }
        )
        self.assertIsNone(off.due)
        self.assertIsNone(off.remind_at)

        local_midnight = datetime(2026, 11, 25, 0, 0).astimezone()
        utc_midnight = local_midnight.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.0000000")
        shifted = parse_task(
            {
                "id": "r3",
                "title": "Tomorrow",
                "status": "notStarted",
                "dueDateTime": {"dateTime": utc_midnight, "timeZone": "UTC"},
            }
        )
        self.assertEqual(shifted.due, date(2026, 11, 25))
        self.assertIsNone(shifted.remind_at)

    def test_default_list_is_marked(self):
        item = parse_list(
            {"id": "L1", "displayName": "Tasks", "wellknownListName": "defaultList"}
        )
        self.assertTrue(item.default)
        other = parse_list({"id": "L2", "displayName": "Home", "wellknownListName": "none"})
        self.assertFalse(other.default)
        self.assertEqual(parse_list({"id": "L3", "displayName": ""}).name, "Tasks")


class TaskFilterTests(unittest.TestCase):
    def test_a_rejected_filter_is_dropped_and_completed_rows_stay_out(self):
        graph = Graph()
        calls = []

        def values(_token, _url, params):
            calls.append(params.get("$filter"))
            if params.get("$filter"):
                return None, 400
            return [
                {"id": "1", "title": "Open", "status": "notStarted"},
                {"id": "2", "title": "Done", "status": "completed"},
            ], 200

        graph._values = values
        tasks, status = graph._open_tasks("token", "list-1")
        self.assertEqual(status, 200)
        self.assertEqual([task.id for task in tasks], ["1"])
        self.assertEqual(graph._task_filter, "client")
        self.assertEqual(calls, ["status ne 'completed'", None])

    def test_an_accepted_filter_is_kept(self):
        graph = Graph()
        calls = []

        def values(_token, _url, params):
            calls.append(params.get("$filter"))
            return [{"id": "1", "title": "Open", "status": "notStarted"}], 200

        graph._values = values
        graph._open_tasks("token", "list-1")
        graph._open_tasks("token", "list-1")
        self.assertEqual(graph._task_filter, "server")
        self.assertEqual(calls, ["status ne 'completed'", "status ne 'completed'"])


class TodoScrollTests(unittest.TestCase):
    def tearDown(self):
        sprites._cache.clear()

    def test_adding_past_six_tasks_keeps_older_tasks_reachable_via_scroll(self):
        root = tk.Tk()
        root.withdraw()
        try:
            noop = lambda *args, **kwargs: None
            card = TodoCard(
                root,
                (320, 260),
                (0, 0),
                1.0,
                on_exit=noop,
                on_sign_in=noop,
                on_retry=noop,
                on_pick=noop,
                on_add=noop,
                on_rename=noop,
                on_complete=noop,
                on_remove=noop,
                on_hide=noop,
                shown=False,
            )
            initial = [Task(f"t{i}", f"Task {i}", None) for i in range(6)]
            card.show_tasks([TaskList("L1", "Tasks", True)], initial, "L1")
            self.assertEqual(card._max_scroll(), 0)

            card.push_task("Brand new 1")
            card.push_task("Brand new 2")
            self.assertEqual(len(card._tasks), 8)
            self.assertTrue(card.has_pending_edit())
            self.assertEqual(card._max_scroll(), 2)
            actions = {hit[4] for hit in card._hits}
            self.assertIn("scroll_down", actions)

            card.activate("scroll_down", None)
            self.assertEqual(card._scroll, 2)
            actions = {hit[4] for hit in card._hits}
            self.assertIn("scroll_up", actions)
            visible_ids = [t.id for t in card._tasks[card._scroll:card._scroll + card._capacity()]]
            self.assertIn("t5", visible_ids)

            card.destroy()
        finally:
            root.destroy()

    def test_hovering_across_task_pill_has_no_dead_zone_and_deletes_on_close(self):
        root = tk.Tk()
        root.withdraw()
        try:
            noop = lambda *args, **kwargs: None
            card = TodoCard(
                root,
                (320, 260),
                (0, 0),
                1.0,
                on_exit=noop,
                on_sign_in=noop,
                on_retry=noop,
                on_pick=noop,
                on_add=noop,
                on_rename=noop,
                on_complete=noop,
                on_remove=noop,
                on_hide=noop,
                shown=False,
                on_important=noop,
            )
            task = Task("t1", "Delete me", None)
            card.show_tasks([TaskList("L1", "Tasks", True)], [task], "L1")
            row_y = 50 + 22
            # Sweep across the entire pill width (16..303) simulating mouse motion.
            seen_actions = set()
            for x in range(16, 304):
                action, payload = card.hit_test(x, row_y)
                self.assertIn(action, ("check", "row", "star", "close"), f"gap at x={x}")
                self.assertIs(payload, task)
                seen_actions.add(action)
                if (action, id(payload)) != card._hot_key:
                    card._hot = action
                    card._hot_payload = payload
                    card._hot_key = (action, id(payload))
                    card.redraw()
            self.assertEqual(seen_actions, {"check", "row", "star", "close"})
            # Clicking star toggles importance, and clicking close removes with undo toast.
            card.activate("star", task)
            self.assertTrue(card._task("t1").important)
            card.activate("close", card._task("t1"))
            self.assertEqual(card._tasks, [])
            self.assertIsNotNone(card._doomed)
            card._clear_doom()
            card.destroy()
        finally:
            root.destroy()

    def test_truncated_long_task_exposes_hover_tooltip_and_short_task_does_not(self):
        root = tk.Tk()
        root.withdraw()
        try:
            noop = lambda *args, **kwargs: None
            card = TodoCard(
                root,
                (320, 260),
                (0, 0),
                1.0,
                on_exit=noop,
                on_sign_in=noop,
                on_retry=noop,
                on_pick=noop,
                on_add=noop,
                on_rename=noop,
                on_complete=noop,
                on_remove=noop,
                on_hide=noop,
                shown=False,
            )
            long_title = "Check a very long task title that definitely overflows the card pill width"
            long_task = Task("t1", long_title, None)
            short_task = Task("t2", "Pmos", None)
            card.show_tasks([TaskList("L1", "Tasks", True)], [long_task, short_task], "L1")

            tip = card.tooltip_for("row", long_task)
            self.assertIsNotNone(tip)
            self.assertEqual(tip[0], long_title)
            self.assertIsNone(card.tooltip_for("close", long_task))
            self.assertIsNone(card.tooltip_for("row", short_task))

            card._over = True
            card._show_tooltip(tip[0], tip[3], tip[1], tip[2])
            self.assertIsNotNone(card._tip_win)
            card.hide_tooltip()
            card.destroy()
        finally:
            root.destroy()

    def test_toggle_important_updates_and_reject_reverts(self):
        root = tk.Tk()
        root.withdraw()
        try:
            calls = []
            noop = lambda *args, **kwargs: None
            card = TodoCard(
                root,
                (320, 260),
                (0, 0),
                1.0,
                on_exit=noop,
                on_sign_in=noop,
                on_retry=noop,
                on_pick=noop,
                on_add=noop,
                on_rename=noop,
                on_complete=noop,
                on_remove=noop,
                on_hide=noop,
                shown=False,
                on_important=lambda tid, imp, prev: calls.append((tid, imp, prev)),
            )
            task = Task("t1", "Finish review", None, False)
            card.show_tasks([TaskList("L1", "Tasks", True)], [task], "L1")
            card._toggle_important(task)
            self.assertEqual(calls, [("t1", True, False)])
            self.assertTrue(card._task("t1").important)

            card.reject_important("t1", False)
            self.assertFalse(card._task("t1").important)

            # Empty list draws without error ("All caught up") and Stack cards toggles menu cleanly.
            card.set_actions(noop, noop, noop, noop, on_stack=noop)
            card.set_can_stack(True)
            labels = [
                card._menu.entrycget(i, "label")
                for i in range((card._menu.index("end") or -1) + 1)
                if card._menu.type(i) in ("command", "checkbutton")
            ]
            self.assertIn("Stack cards", labels)
            card.set_can_stack(False)
            labels_after = [
                card._menu.entrycget(i, "label")
                for i in range((card._menu.index("end") or -1) + 1)
                if card._menu.type(i) in ("command", "checkbutton")
            ]
            self.assertNotIn("Stack cards", labels_after)

            card.show_tasks([TaskList("L1", "Tasks", True)], [], "L1")
            card.destroy()
        finally:
            root.destroy()

    def test_checkbox_click_survives_jitter_and_open_add_entry(self):
        root = tk.Tk()
        root.withdraw()
        try:
            completed = []
            noop = lambda *args, **kwargs: None
            # Test at 200% DPI scaling where 4 px jitter previously cancelled clicks.
            card = TodoCard(
                root,
                (640, 520),
                (0, 0),
                2.0,
                on_exit=noop,
                on_sign_in=noop,
                on_retry=noop,
                on_pick=noop,
                on_add=noop,
                on_rename=noop,
                on_complete=lambda tid, done: completed.append((tid, done)),
                on_remove=noop,
                on_hide=noop,
                shown=False,
            )
            task = Task("t1", "Check me", None)
            card.show_tasks([TaskList("L1", "Tasks", True)], [task], "L1")

            # Open the persistent Add entry, then click the checkbox with slight mouse drift.
            card._begin_add()
            self.assertIsNotNone(card._editing)
            check_x = card.s(24)
            check_y = card.s(50 + 22)
            card._press(_Mouse(check_x, check_y, check_x, check_y))
            card._drag_to(_Mouse(check_x + 8, check_y + 4, check_x + 8, check_y + 4))
            card._release(_Mouse(check_x + 8, check_y + 4, check_x + 8, check_y + 4))

            self.assertIsNone(card._editing)
            self.assertEqual(completed, [("t1", True)])
            self.assertIn("t1", card._fading)

            # Fading row exposes an explicit "undo_complete" target and clicking reverses it.
            actions = {hit[4] for hit in card._hits}
            self.assertIn("undo_complete", actions)
            card.activate("undo_complete", task)
            self.assertEqual(completed, [("t1", True), ("t1", False)])
            self.assertNotIn("t1", card._fading)
            card.destroy()
        finally:
            root.destroy()

    def test_local_task_completes_both_during_and_after_fade(self):
        root = tk.Tk()
        root.withdraw()
        try:
            completed = []
            noop = lambda *args, **kwargs: None
            card = TodoCard(
                root,
                (320, 260),
                (0, 0),
                1.0,
                on_exit=noop,
                on_sign_in=noop,
                on_retry=noop,
                on_pick=noop,
                on_add=noop,
                on_rename=noop,
                on_complete=lambda tid, done: completed.append((tid, done)),
                on_remove=noop,
                on_hide=noop,
                shown=False,
            )
            card.show_tasks([TaskList("L1", "Tasks", True)], [], "L1")

            # Case 1: complete while still local, swap arrives during 2 s fade.
            temp1 = card.push_task("Fast check")
            card.activate("check", card._task(temp1))
            self.assertIn(temp1, card._fading)
            self.assertEqual(completed, [])
            self.assertEqual(card.swapped(temp1, Task("real-1", "Fast check", None)), "done")
            self.assertIn("real-1", card._fading)

            # Case 2: complete while still local, 2 s fade finishes before swap arrives.
            temp2 = card.push_task("Slow network")
            card.activate("check", card._task(temp2))
            card._step_fade(temp2, 5)
            self.assertIsNone(card._task(temp2))
            self.assertTrue(card.has_pending_edit())
            self.assertEqual(card.swapped(temp2, Task("real-2", "Slow network", None)), "done")
            self.assertNotIn(temp2, card._pending_done)

            card.destroy()
        finally:
            root.destroy()

    def test_drag_to_reorder_moves_task_and_reset_restores_default_order(self):
        root = tk.Tk()
        root.withdraw()
        try:
            reorders = []
            noop = lambda *args, **kwargs: None
            card = TodoCard(
                root,
                (320, 260),
                (0, 0),
                1.0,
                on_exit=noop,
                on_sign_in=noop,
                on_retry=noop,
                on_pick=noop,
                on_add=noop,
                on_rename=noop,
                on_complete=noop,
                on_remove=noop,
                on_hide=noop,
                shown=False,
                on_important=noop,
                on_reorder=lambda lid, ids: reorders.append((lid, ids)),
            )
            t1 = Task("t1", "First", date(2026, 11, 24))
            t2 = Task("t2", "Second", None, important=True)
            t3 = Task("t3", "Third", None)
            card.show_tasks([TaskList("L1", "Tasks", True)], [t1, t2, t3], "L1")

            # Drag row 0 (t1) down past row 2 (t3).
            start_x, start_y = 120, 50 + 22
            drop_y = 50 + 3 * 50 - 4
            card._press(_Mouse(start_x, start_y, start_x, start_y))
            card._drag_to(_Mouse(start_x, drop_y, start_x, drop_y))
            self.assertIsNotNone(card._dragging)
            self.assertTrue(card.has_pending_edit())
            card._release(_Mouse(start_x, drop_y, start_x, drop_y))

            self.assertIsNone(card._dragging)
            self.assertEqual([t.id for t in card._tasks], ["t2", "t3", "t1"])
            self.assertEqual(reorders, [("L1", ("t2", "t3", "t1"))])

            # Reset order restores time-sensitive task (t1) to the top and clears saved order.
            card._reset_order()
            self.assertEqual([t.id for t in card._tasks], ["t1", "t2", "t3"])
            self.assertEqual(reorders[-1], ("L1", None))

            # Render both dark and light themes across varied task states without error.
            for mode in ("dark", "light"):
                theme.apply(mode)
                sprites.clear_cache()
                card.apply_theme()
                card._hot = "star"
                card._hot_payload = t2
                card.redraw()
                card._hot = "close"
                card._hot_payload = t1
                card.redraw()
            card.destroy()
        finally:
            theme.apply("light")
            root.destroy()


class _Mouse:
    def __init__(self, x, y, x_root, y_root):
        self.x = x
        self.y = y
        self.x_root = x_root
        self.y_root = y_root

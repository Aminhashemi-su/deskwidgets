"""Races between To Do edits, list switches, refreshes, and sign-in hiccups. No network."""

import tkinter as tk
import unittest

import pymsalruntime

from deskwidgets import auth, sprites
from deskwidgets.app import App
from deskwidgets.cards.todo_card import TodoCard
from deskwidgets.model import Task, TaskList


def _card(root, removed):
    noop = lambda *args, **kwargs: None
    return TodoCard(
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
        on_remove=lambda task, index: removed.append((task.id, index)),
        on_hide=noop,
        shown=False,
    )


class TodoCardRaceTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.removed = []
        self.card = _card(self.root, self.removed)
        self.lists = [TaskList("A", "Tasks", True)]

    def tearDown(self):
        self.card.destroy()
        self.root.destroy()
        sprites._cache.clear()

    def test_refresh_in_undo_window_does_not_resurrect_and_undo_does_not_duplicate(self):
        a, b = Task("a", "Alpha", None), Task("b", "Beta", None)
        self.card.show_tasks(self.lists, [a, b], "A")
        self.card._delete(a)
        self.card.show_tasks(self.lists, [a, b], "A")  # server still has it
        self.assertEqual([t.id for t in self.card._tasks], ["b"])
        self.card._undo_delete()
        self.assertEqual(sorted(t.id for t in self.card._tasks), ["a", "b"])

    def test_refresh_keeps_tasks_that_are_still_being_created(self):
        self.card.show_tasks(self.lists, [Task("a", "Alpha", None)], "A")
        temp = self.card.push_task("Not saved yet")
        self.card.show_tasks(self.lists, [Task("a", "Alpha", None)], "A")
        self.assertEqual([t.id for t in self.card._tasks], [temp, "a"])

    def test_local_task_deleted_before_its_post_returns_is_dropped_on_swap(self):
        self.card.show_tasks(self.lists, [], "A")
        temp = self.card.push_task("Oops")
        self.card._delete(self.card._task(temp))
        self.card._commit_delete()  # 5 s passed, POST still pending
        self.assertEqual(self.removed, [])  # nothing to delete on the server yet
        self.assertEqual(self.card.swapped(temp, Task("real", "Oops", None)), "drop")
        self.assertIsNone(self.card._task("real"))

    def test_commit_pending_delete_sends_it_now(self):
        a = Task("a", "Alpha", None)
        self.card.show_tasks(self.lists, [a], "A")
        self.card._delete(a)
        self.card.commit_pending_delete()
        self.assertEqual(self.removed, [("a", 0)])
        self.assertIsNone(self.card._doom_timer)
        self.card.commit_pending_delete()  # idempotent
        self.assertEqual(len(self.removed), 1)


class _Worker:
    def __init__(self):
        self.jobs = []

    def submit(self, work, done):
        self.jobs.append((work, done))


class _Graph:
    def __init__(self):
        self.calls = []

    def create_task(self, token, list_id, title):
        self.calls.append(("POST", list_id, title))
        return 201, Task("real", title, None)

    def update_task(self, token, list_id, task_id, patch):
        self.calls.append(("PATCH", list_id, task_id))
        return 200

    def remove_task(self, token, list_id, task_id):
        self.calls.append(("DELETE", list_id, task_id))
        return 204


class _Auth:
    def silent_token(self, force_refresh=False):
        return "tok"


class _Todo:
    hwnd = 0

    def __init__(self, log):
        self.log = log

    def commit_pending_delete(self):
        self.log.append("commit")

    def show_loading(self, clear):
        self.log.append("loading")


def _app(list_id):
    app = object.__new__(App)
    app._list_id = list_id
    app._edits = 0
    app._worker = _Worker()
    app._graph = _Graph()
    app._auth = _Auth()
    return app


class AppWriteTargetTests(unittest.TestCase):
    def test_every_write_goes_to_the_list_it_was_made_in(self):
        app = _app("A")
        app._add_task("local-1", "Buy milk")
        app._rename_task("t1", "Renamed", "Old")
        app._set_task_importance("t1", True, False)
        app._complete_task("t1", True)
        app._remove_task(Task("t2", "Gone", None), 0)
        app._list_id = "B"  # user switched lists while the worker was busy
        for work, _done in app._worker.jobs:
            work()
        self.assertEqual({call[1] for call in app._graph.calls}, {"A"})

    def test_switching_lists_sends_the_pending_delete_first(self):
        steps = []
        app = _app("A")
        app._todo = _Todo(steps)
        app._save = lambda: steps.append(("save", app._list_id))
        app._load = lambda *args, **kwargs: steps.append("load")
        app._pick_list("B")
        self.assertEqual(steps, ["commit", ("save", "B"), "loading", "load"])


class _Error:
    def __init__(self, status):
        self._status = status

    def get_status(self):
        return self._status


class _Result:
    def __init__(self, status):
        self._error = _Error(status)

    def get_error(self):
        return self._error


class TransientAuthTests(unittest.TestCase):
    def test_network_errors_are_transient_and_interaction_required_is_not(self):
        client = auth.Auth()
        client._accept(_Result(pymsalruntime.Response_Status.Status_NoNetwork), 0)
        self.assertTrue(client.last_failure_transient())
        client._accept(_Result(pymsalruntime.Response_Status.Status_InteractionRequired), 0)
        self.assertFalse(client.last_failure_transient())


if __name__ == "__main__":
    unittest.main()


class ExitFlushTests(unittest.TestCase):
    def test_exit_join_lets_every_queued_write_run(self):
        """Regression: the worker blocked handing a result to the Tk thread stuck in join()."""
        import time

        from deskwidgets.worker import Worker

        root = tk.Tk()
        root.withdraw()
        worker = Worker(lambda ms, fn: root.after(ms, fn))
        ran, took = [], []

        def job(i):
            def run():
                time.sleep(0.05)
                ran.append(i)
                return i
            return run

        def exit_now():
            for i in range(3):
                worker.submit(job(i), lambda value, error: None)
            worker.shutdown()
            start = time.monotonic()
            worker.join(3.0)
            took.append(time.monotonic() - start)
            root.quit()

        root.after(50, exit_now)
        root.mainloop()
        root.destroy()
        self.assertEqual(ran, [0, 1, 2])
        self.assertLess(took[0], 2.0)


class SwapInUndoWindowTests(unittest.TestCase):
    def test_task_saved_during_its_undo_window_stays_undoable_and_is_deleted_once(self):
        root = tk.Tk()
        root.withdraw()
        removed = []
        card = _card(root, removed)
        try:
            card.show_tasks([TaskList("A", "Tasks", True)], [], "A")
            temp = card.push_task("Typo")
            card._delete(card._task(temp))
            self.assertIsNone(card.swapped(temp, Task("real", "Typo", None)))  # no instant DELETE
            card._undo_delete()
            self.assertIsNotNone(card._task("real"))
            card._delete(card._task("real"))
            card._commit_delete()
            self.assertEqual(removed, [("real", 0)])
        finally:
            card.destroy()
            root.destroy()
            sprites._cache.clear()


class BrokerTimeoutTests(unittest.TestCase):
    def test_account_lookup_timeout_is_transient_not_a_sign_out(self):
        from unittest import mock

        client = auth.Auth()
        client._account_id = "acct"
        with mock.patch.object(auth, "_read_account", return_value=auth._UNAVAILABLE), \
                mock.patch.object(auth.Auth, "_ensure_pii_off", lambda self: None):
            self.assertIsNone(client.silent_token())
        self.assertTrue(client.last_failure_transient())

    def test_retry_before_first_sign_in_does_a_full_startup_load(self):
        app = object.__new__(App)
        app._signed_in = False
        app._signed_out = False
        app._exiting = False
        app._startup_retry_after = None
        loads = []
        app._load = lambda mode, **kwargs: loads.append((mode, kwargs.get("with_tasks")))
        app._calendar = type("C", (), {"hwnd": 0})()
        app._retry()  # calendar's Retry
        self.assertEqual(loads, [("startup", True)])


class EarlyTasksTests(unittest.TestCase):
    def test_tasks_shown_before_google_are_applied_once_and_not_on_first_sign_in(self):
        app = object.__new__(App)
        app._task_gen = 7
        app._exiting = False
        app._early_tasks_gen = None
        finished = []
        app._finish_tasks = lambda gen, load, status, retry: finished.append(gen)
        app._signed_in = False
        app._show_early_tasks(7, ("load", 200, None))
        self.assertEqual(finished, [])  # first sign-in: wait for the whole load
        app._signed_in = True
        app._show_early_tasks(6, ("load", 200, None))
        self.assertEqual(finished, [])  # stale generation
        app._show_early_tasks(7, ("load", 200, None))
        self.assertEqual((finished, app._early_tasks_gen), ([7], 7))

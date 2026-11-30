"""App side of the Widgets board: actions, tokens, launch flags. No network, no COM registration."""

import json
import unittest
from unittest import mock

from deskwidgets import app as app_module
from deskwidgets import widgethost as wh
from deskwidgets import widgetview as wv
from deskwidgets.app import App
from deskwidgets.model import Task


def _app(tasks):
    host = wh.Host("12345678-1234-1234-1234-123456789abc", wv.KINDS, lambda *event: None)
    host._remember("w1", "todo", "medium", True)
    sent = []
    host.update = lambda widget_id, template, data, state=None: sent.append(json.loads(data))
    app = App.__new__(App)
    for name, value in dict(
        _headless=False, _widgets=host, _exiting=False, _signed_in=True, _signed_out=False,
        _widget_out=False, _widget_sent={}, _widget_tokens={}, _widget_events=(), _widget_list=("L", "List"),
        _widget_tick_after=None, _widget_actions=[], _widget_issuer=wv.Tokens(), _widget_tasks=tuple(tasks),
        _widget_hidden={},
    ).items():
        setattr(app, name, value)
    app.root = mock.Mock()
    app.completed = []
    app._complete_task = lambda task_id, done, list_id=None, from_widget=False: app.completed.append(task_id)
    return app, sent


class WidgetActionTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(app_module.winapi, "session_locked", return_value=False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_two_quick_taps_complete_exactly_the_tapped_tasks(self):
        app, sent = _app(Task(f"id{i}", f"task {i}", None) for i in (1, 2, 3))
        app._publish_widgets()
        card = (sent[-1]["hero"] + sent[-1]["rows"])  # what the board shows; it has not redrawn between the taps
        app._widget_action("w1", "complete", json.dumps({"t": card[0]["t"]}))
        app._widget_action("w1", "complete", json.dumps({"t": card[1]["t"]}))
        self.assertEqual(app.completed, ["id1", "id2"])

    def test_stale_and_foreign_tokens_are_ignored(self):
        app, sent = _app([Task("id1", "a", None)])
        app._publish_widgets()
        token = (sent[-1]["hero"] + sent[-1]["rows"])[0]["t"]
        app._widget_action("w1", "complete", json.dumps({"t": token}))
        app._widget_action("w1", "complete", json.dumps({"t": token}))  # already done
        app._widget_action("w1", "complete", json.dumps({"t": "t999"}))
        app._widget_action("other", "complete", json.dumps({"t": token}))
        self.assertEqual(app.completed, ["id1"])

    def test_rate_limit_and_locked_session(self):
        app, sent = _app(Task(f"id{i}", "t", None) for i in range(20))
        app._publish_widgets()
        for _ in range(app_module._WIDGET_ACTIONS):
            app._widget_action("w1", "refresh_bogus", "")
        app._widget_action("w1", "complete", json.dumps({"t": (sent[-1]["hero"] + sent[-1]["rows"])[0]["t"]}))
        self.assertEqual(app.completed, [])
        app, sent = _app([Task("id1", "a", None)])
        app._publish_widgets()
        with mock.patch.object(app_module.winapi, "session_locked", return_value=True):
            app._widget_action("w1", "complete", json.dumps({"t": (sent[-1]["hero"] + sent[-1]["rows"])[0]["t"]}))
        self.assertEqual(app.completed, [])


    def test_failed_completion_brings_the_task_back_in_place(self):
        app, sent = _app(Task(f"id{i}", f"task {i}", None) for i in (1, 2, 3))
        app.refresh_tasks = lambda: None  # offline: no reload can restore it
        app._publish_widgets()
        middle = (sent[-1]["hero"] + sent[-1]["rows"])[1]["t"]
        app._widget_action("w1", "complete", json.dumps({"t": middle}))
        self.assertEqual([t.id for t in app._widget_tasks], ["id1", "id3"])
        app._widget_completed("id2", ok=False)
        self.assertEqual([t.id for t in app._widget_tasks], ["id1", "id2", "id3"])


class LifecycleTests(unittest.TestCase):
    def test_inactive_recovered_widget_does_not_keep_a_headless_copy_alive(self):
        app, sent = _app([])
        app._widgets._widgets["w1"].active = False
        app._headless = True
        app._widget_idle_after = None
        app._arm_widget_idle = mock.Mock()
        app._cancel_widget_idle = mock.Mock()
        app._refresh_for_widgets = mock.Mock()
        app.on_widget_event("recover", "w1")
        self.assertEqual(sent, [])  # nothing drawn for a widget nobody sees
        app._refresh_for_widgets.assert_not_called()
        app._arm_widget_idle.assert_called_once()

    def test_card_follows_this_month_only_when_nobody_is_browsing(self):
        from datetime import date, timedelta

        app = App.__new__(App)
        app._jump_today = mock.Mock()
        first = date.today().replace(day=1)
        last_month = (first - timedelta(days=1)).replace(day=1)
        for month, headless, shown, rollover, jumps in (
            (first, True, False, False, False),  # already there
            (last_month, False, True, False, False),  # user browsing on screen
            (last_month, False, True, True, True),  # midnight on the 1st
            (last_month, True, False, False, True),  # headless
            (last_month, False, False, False, True),  # card hidden
        ):
            app._jump_today.reset_mock()
            app._month, app._headless, app._calendar_shown = month, headless, shown
            app._follow_this_month(rollover=rollover)
            self.assertEqual(app._jump_today.called, jumps, (month, headless, shown, rollover))

    def test_quiet_show_never_takes_focus(self):
        app = App.__new__(App)
        app._headless = False
        app._calendar_shown = app._todo_shown = False
        app._tray = None
        app._raise_briefly = mock.Mock()
        app.show_cards(quiet=True)
        app._raise_briefly.assert_called_once_with(focus=False)
        self.assertFalse(app._calendar_shown)  # a login launch keeps hidden cards hidden


class LaunchTests(unittest.TestCase):
    def test_provider_launch_flags(self):
        self.assertTrue(app_module._provider_launch(["--widget-provider", "-Embedding"]))
        self.assertTrue(app_module._provider_launch(["/Embedding"]))
        self.assertFalse(app_module._provider_launch(["--startup"]))
        self.assertFalse(app_module._provider_launch([]))


if __name__ == "__main__":
    unittest.main()

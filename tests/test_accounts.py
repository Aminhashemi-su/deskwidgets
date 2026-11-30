"""Several Microsoft accounts: picker, remembered account, switching, sign-out.
No window, no network, no real broker calls."""

import time
import unittest
from unittest import mock

import pymsalruntime

from deskwidgets import auth
from deskwidgets.app import App


class _Account:
    def __init__(self, account_id, username):
        self._id = account_id
        self._username = username

    def get_account_id(self):
        return self._id

    def get_user_name(self):
        return self._username


class _Error:
    def __init__(self, status):
        self._status = status

    def get_status(self):
        return self._status


class _Result:
    def __init__(self, token="", account=None, error=None):
        self._token = token
        self._account = account
        self._error = error

    def get_error(self):
        return self._error

    def get_access_token(self):
        return self._token

    def get_access_token_expiry_time(self):
        return int(time.time()) + 3600

    def get_account(self):
        return self._account

    def get_id_token(self):
        return None


class _Read:
    def __init__(self, account=None, error=None):
        self._account = account
        self._error = error

    def get_error(self):
        return self._error

    def get_account(self):
        return self._account


class _Discover:
    def __init__(self, accounts, error=None):
        self._accounts = accounts
        self._error = error

    def get_error(self):
        return self._error

    def get_accounts(self):
        return self._accounts


def _no_silent_default(*_args):
    raise AssertionError("signed in with the Windows default account")


class AuthAccountTests(unittest.TestCase):
    def test_startup_uses_the_remembered_account_not_the_windows_default(self):
        b = _Account("acc-B", "b@example.com")
        reads = []

        def read(account_id, _cid, cb):
            reads.append(account_id)
            cb(_Read(b))

        with (
            mock.patch.object(pymsalruntime, "set_is_pii_enabled"),
            mock.patch.object(pymsalruntime, "signin_silently", side_effect=_no_silent_default),
            mock.patch.object(pymsalruntime, "read_account_by_id", side_effect=read),
            mock.patch.object(
                pymsalruntime,
                "acquire_token_silently",
                side_effect=lambda _p, _c, _a, cb: cb(_Result("tok-B", b)),
            ),
        ):
            client = auth.Auth("acc-B")
            self.assertEqual(client.startup_token(0), "tok-B")
        self.assertEqual(reads, ["acc-B"])
        self.assertEqual(client.account_id(), "acc-B")
        self.assertEqual(client.account_name(), "b@example.com")

    def test_a_remembered_account_that_is_gone_shows_sign_in_instead_of_switching(self):
        with (
            mock.patch.object(pymsalruntime, "set_is_pii_enabled"),
            mock.patch.object(pymsalruntime, "signin_silently", side_effect=_no_silent_default),
            mock.patch.object(
                pymsalruntime,
                "read_account_by_id",
                side_effect=lambda _a, _c, cb: cb(
                    _Read(error=_Error(pymsalruntime.Response_Status.Status_AccountNotFound))
                ),
            ),
        ):
            client = auth.Auth("acc-B")
            self.assertIsNone(client.startup_token(0))
        self.assertFalse(client.last_failure_transient())
        self.assertIsNone(client.account_id())

    def test_a_remembered_account_offline_is_transient_and_kept(self):
        with (
            mock.patch.object(pymsalruntime, "set_is_pii_enabled"),
            mock.patch.object(pymsalruntime, "signin_silently", side_effect=_no_silent_default),
            mock.patch.object(
                pymsalruntime,
                "read_account_by_id",
                side_effect=lambda _a, _c, cb: cb(
                    _Read(error=_Error(pymsalruntime.Response_Status.Status_NoNetwork))
                ),
            ),
        ):
            client = auth.Auth("acc-B")
            self.assertIsNone(client.startup_token(0))
        self.assertTrue(client.last_failure_transient())
        self.assertEqual(client.account_id(), "acc-B")

    def test_first_run_without_a_remembered_account_uses_the_default_account(self):
        a = _Account("acc-A", "a@example.com")
        with (
            mock.patch.object(pymsalruntime, "set_is_pii_enabled"),
            mock.patch.object(
                pymsalruntime, "signin_silently", side_effect=lambda _p, _c, cb: cb(_Result("tok-A", a))
            ),
        ):
            client = auth.Auth()
            self.assertEqual(client.startup_token(0), "tok-A")
        self.assertEqual(client.account_id(), "acc-A")

    def test_switch_to_drops_a_result_for_the_previous_account(self):
        a = _Account("acc-A", "a@example.com")
        b = _Account("acc-B", "b@example.com")
        with (
            mock.patch.object(pymsalruntime, "set_is_pii_enabled"),
            mock.patch.object(
                pymsalruntime, "read_account_by_id", side_effect=lambda _i, _c, cb: cb(_Read(b))
            ),
            mock.patch.object(
                pymsalruntime,
                "acquire_token_silently",
                side_effect=lambda _p, _c, _a, cb: cb(_Result("tok-B", b)),
            ),
        ):
            client = auth.Auth()
            client._account_id = "acc-A"
            client._username = "a@example.com"
            old_gen = client._gen
            self.assertEqual(client.switch_to("acc-B"), "tok-B")
            self.assertIsNone(client._accept(_Result("tok-A", a), old_gen))
        self.assertEqual(client.account_id(), "acc-B")
        self.assertEqual(client.account_name(), "b@example.com")
        self.assertEqual(client.silent_token(), "tok-B")
        self.assertIsNone(client.switch_to(""))

    def test_accounts_lists_broker_accounts_and_always_the_active_one(self):
        a = _Account("acc-A", "  a@example.com ")
        b = _Account("acc-B", "b@example.com")
        client = auth.Auth()
        client._account_id = "acc-B"
        with (
            mock.patch.object(pymsalruntime, "set_is_pii_enabled"),
            mock.patch.object(
                pymsalruntime,
                "discover_accounts",
                side_effect=lambda _id, _c, cb: cb(_Discover([a, b, a, _Account("", "x")])),
            ),
        ):
            self.assertEqual(
                client.accounts(), [("acc-A", "a@example.com"), ("acc-B", "b@example.com")]
            )
        with (
            mock.patch.object(pymsalruntime, "set_is_pii_enabled"),
            mock.patch.object(
                pymsalruntime,
                "discover_accounts",
                side_effect=lambda _id, _c, cb: cb(
                    _Discover([], _Error(pymsalruntime.Response_Status.Status_Unexpected))
                ),
            ),
        ):
            # The broker could not answer: None, so the app keeps the list it has.
            self.assertIsNone(client.accounts())

    def test_sign_out_of_a_named_account_keeps_the_active_one(self):
        """Regression: a Sign out queued behind a switch signed out the account being
        switched to instead of the one the user was looking at."""
        a = _Account("acc-A", "a@example.com")
        signed_out = []
        client = auth.Auth()
        client._account_id = "acc-B"
        client._access_token = "tok-B"
        client._access_until = time.monotonic() + 600
        with (
            mock.patch.object(pymsalruntime, "set_is_pii_enabled"),
            mock.patch.object(auth, "_read_account", return_value=a),
            mock.patch.object(
                pymsalruntime,
                "signout_silently",
                side_effect=lambda _c, _i, acct, cb: (signed_out.append(acct.get_account_id()), cb(None)),
            ),
        ):
            client.sign_out("acc-A")
        self.assertEqual(signed_out, ["acc-A"])
        self.assertEqual(client.account_id(), "acc-B")
        self.assertEqual(client.silent_token(), "tok-B")


    def test_a_signed_out_account_stays_hidden_and_is_signed_out_again_online(self):
        """Regression: an offline Sign out never reached the broker, so the account came
        back in the menu and a later Sign out switched silently into it."""
        a = _Account("acc-A", "a@example.com")
        b = _Account("acc-B", "b@example.com")
        broker_sign_outs = []

        def record_sign_out(_client, _cid, account, cb):
            broker_sign_outs.append(account.get_account_id())
            cb(None)

        client = auth.Auth()
        client._account_id = "acc-A"
        with (
            mock.patch.object(pymsalruntime, "set_is_pii_enabled"),
            mock.patch.object(auth, "_read_account", return_value=auth._UNAVAILABLE),
            mock.patch.object(pymsalruntime, "signout_silently", side_effect=record_sign_out),
        ):
            client.sign_out("acc-A")
        self.assertEqual(broker_sign_outs, [])  # offline: the broker was not reached
        client._account_id = "acc-B"
        discover = mock.patch.object(
            pymsalruntime, "discover_accounts", side_effect=lambda _i, _c, cb: cb(_Discover([a, b]))
        )
        with (
            mock.patch.object(pymsalruntime, "set_is_pii_enabled"),
            mock.patch.object(pymsalruntime, "signout_silently", side_effect=record_sign_out),
            discover,
        ):
            self.assertEqual(client.accounts(), [("acc-B", "b@example.com")])
        self.assertEqual(broker_sign_outs, ["acc-A"])  # retried once the broker listed it
        with (
            mock.patch.object(pymsalruntime, "set_is_pii_enabled"),
            mock.patch.object(
                pymsalruntime,
                "signin_interactively",
                side_effect=lambda _h, _p, _c, _hint, cb: cb(_Result("tok-A", a)),
            ),
        ):
            self.assertEqual(client.interactive_token(1), "tok-A")
        with mock.patch.object(pymsalruntime, "set_is_pii_enabled"), discover:
            self.assertEqual([x for x, _n in client.accounts()], ["acc-A", "acc-B"])

    def test_sign_out_needs_an_account(self):
        client = auth.Auth()
        client._account_id = "acc-B"
        with mock.patch.object(auth, "_read_account", side_effect=AssertionError("broker")):
            client.sign_out(None)
            client.sign_out("")
        self.assertEqual(client.account_id(), "acc-B")


class _Card:
    hwnd = 0

    def __init__(self, log=None):
        self.log = log if log is not None else []
        self.accounts = None
        self.session = None

    def commit_pending_delete(self):
        self.log.append("commit")

    def set_accounts(self, accounts, active):
        self.accounts = (tuple(accounts), active)

    def show_loading(self, clear):
        pass

    def set_session(self, signed_in, name):
        self.session = (signed_in, name)

    def origin(self):
        return (0, 0)


class _RunWorker:
    """Runs each job at once and keeps the done callbacks for the test to deliver."""

    def __init__(self, log):
        self.log = log
        self.pending = []

    def submit(self, fn, done):
        self.log.append("job")
        self.pending.append((fn(), done))


class _FakeAuth:
    def __init__(self):
        self.signed_out = []

    def sign_out(self, account_id):
        self.signed_out.append(account_id)

    def accounts(self):
        return []


def _app(log):
    app = object.__new__(App)
    app._exiting = False
    app._signed_in = True
    app._signed_out = False
    app._account_id = "A"
    app._accounts = (("A", "a@x"), ("B", "b@x"))
    app._accounts_version = 0
    app._account_lists = {"A": "LA", "B": "LB"}
    app._next_account = None
    app._switching = False
    app._list_id = "LA"
    app._task_order = {"LA": ("t1",)}
    app._calendar = _Card(log)
    app._todo = _Card(log)
    app._worker = _RunWorker(log)
    app._auth = _FakeAuth()
    app._save = lambda: log.append(("save", app._account_id, app._list_id))
    app._clear_account_view = lambda: log.append("clear")
    app._publish_widgets = lambda: None
    app._load = lambda mode, **kw: log.append(("load", mode, kw.get("account")))
    app._show_signed_out = lambda: log.append("signed_out")
    return app


def _real_save(app):
    """Let App._save run for real; returns the list of State objects it would write."""
    del app._save
    app._state_path = "unused"
    app._hidden = set()
    app._stacked = True
    app._calendar_shown = app._todo_shown = True
    app._layout = "upnext"
    app._glass = True
    written = []
    patcher = mock.patch("deskwidgets.app.state.save", side_effect=lambda _p, s: written.append(s))
    patcher.start()
    return written, patcher


class AppAccountTests(unittest.TestCase):
    def test_switching_sends_the_pending_delete_then_loads_the_other_account(self):
        log = []
        app = _app(log)
        app.switch_account("A")  # already active
        app.switch_account("Z")  # unknown
        self.assertEqual(log, [])
        app.switch_account("B")
        self.assertEqual(log, ["commit", "clear", ("load", "switch", "B")])
        self.assertEqual(app._calendar.session, (True, None))  # no stale name meanwhile
        self.assertTrue(app._switching)

    def test_picking_the_shown_account_during_a_switch_cancels_it(self):
        log = []
        app = _app(log)
        app.switch_account("B")
        app.switch_account("A")  # changed their mind before B finished loading
        self.assertEqual(log[-1], ("load", "switch", "A"))

    def test_adopting_an_account_keeps_each_accounts_to_do_list(self):
        app = _app([])
        app._list_id = "LA2"  # user picked another list in A
        app._cal_cache = {("x", "y"): 1}
        self.assertTrue(app._adopt_account("B", "LB"))
        self.assertEqual(app._account_lists["A"], "LA2")
        self.assertEqual(app._list_id, "LB")
        self.assertEqual(app._cal_cache, {})
        self.assertEqual(app._account_id, "B")
        self.assertFalse(app._adopt_account("B", "LB"))
        self.assertTrue(app._adopt_account("C", None))  # new account: default list
        self.assertIsNone(app._list_id)
        self.assertIn("C", [a for a, _n in app._accounts])

    def test_signing_out_one_of_two_accounts_switches_to_the_other(self):
        log = []
        app = _app(log)
        app.sign_out()
        self.assertEqual(log[0], "commit")
        self.assertEqual(app._auth.signed_out, ["A"])
        self.assertLess(log.index("job"), log.index(("load", "switch", "B")))
        self.assertNotIn("signed_out", log)
        self.assertFalse(app._signed_out)
        self.assertNotIn("A", app._account_lists)
        self.assertEqual(app._accounts, (("B", "b@x"),))
        self.assertEqual(app._calendar.accounts, ((("B", "b@x"),), None))
        self.assertEqual(app._calendar.session, (True, None))  # not the signed-out name
        self.assertEqual(app._task_order, {"LA": ("t1",)})

    def test_sign_out_saves_the_next_account_before_the_switch_finishes(self):
        """Regression: state.json had no account while the switch ran, so a restart
        then signed in with the Windows default account."""
        app = _app([])
        written, patcher = _real_save(app)
        self.addCleanup(patcher.stop)
        app.sign_out()
        self.assertEqual([s.account_id for s in written], ["B"])
        self.assertEqual(written[0].account_lists, {"B": "LB"})
        self.assertFalse(written[0].signed_out)

    def test_save_records_the_current_list_without_touching_app_state(self):
        app = _app([])
        written, patcher = _real_save(app)
        self.addCleanup(patcher.stop)
        app._list_id = "LA2"
        app._save()
        self.assertEqual(written[0].account_id, "A")
        self.assertEqual(written[0].account_lists, {"A": "LA2", "B": "LB"})
        self.assertEqual(app._account_lists, {"A": "LA", "B": "LB"})

    def test_a_second_sign_out_during_that_switch_is_ignored(self):
        log = []
        app = _app(log)
        app.sign_out()
        count = len(log)
        app.sign_out()  # the switch to B has not finished yet
        self.assertEqual(len(log), count)
        self.assertEqual(app._auth.signed_out, ["A"])
        self.assertEqual(app._accounts, (("B", "b@x"),))

    def test_sign_out_with_no_known_account_never_reaches_the_broker(self):
        app = _app([])
        app._account_id = None
        app._accounts = ()
        app.sign_out()
        self.assertEqual(app._auth.signed_out, [])
        self.assertTrue(app._signed_out)

    def test_a_late_account_list_cannot_bring_back_a_signed_out_account(self):
        app = _app([])
        app._refresh_accounts()  # discovery queued while A and B are signed in
        _value, done = app._worker.pending[0]
        app.sign_out()  # signs out A
        done([("A", "a@x"), ("B", "b@x")], None)  # discovery result arrives late
        self.assertEqual(app._accounts, (("B", "b@x"),))

    def test_accounts_the_broker_no_longer_has_lose_their_saved_list(self):
        log = []
        app = _app(log)
        app._account_lists = {"A": "LA", "B": "LB", "Gone": "LG"}
        app._refresh_accounts()
        _value, done = app._worker.pending[0]
        done([("A", "a@x"), ("B", "b@x")], None)
        self.assertEqual(app._account_lists, {"A": "LA", "B": "LB"})
        self.assertIn(("save", "A", "LA"), log)

    def test_adopting_forgets_what_was_shown_for_the_previous_account(self):
        app = _app([])
        app._cal_cache = {}
        app._have = app._tasks_ok = True
        app._widget_events = ("a-event",)
        app._widget_tasks = ("a-task",)
        app._adopt_account("B", "LB")
        self.assertFalse(app._have or app._tasks_ok)
        self.assertIsNone(app._widget_events)
        self.assertIsNone(app._widget_tasks)

    def test_signing_out_the_last_account_stays_signed_out(self):
        log = []
        app = _app(log)
        app._accounts = (("A", "a@x"),)
        app.sign_out()
        self.assertIn("signed_out", log)
        self.assertEqual(app._auth.signed_out, ["A"])
        self.assertTrue(app._signed_out)
        self.assertIsNone(app._account_id)
        self.assertIsNone(app._list_id)
        self.assertEqual(app._task_order, {})
        self.assertFalse(any(entry[:2] == ("load", "switch") for entry in log if isinstance(entry, tuple)))


class _SyncWorker:
    """Runs each job and its done callback at once. Exceptions fail the test."""

    def __init__(self):
        self.posted = []

    def submit(self, fn, done):
        done(fn(), None)

    def post(self, done):
        self.posted.append(done)


class _Graph:
    def __init__(self):
        self.cleared = 0

    def clear_cache(self):
        self.cleared += 1


class _SwitchAuth:
    def __init__(self):
        self._id = "A"

    def switch_to(self, account_id):
        self._id = account_id
        return "tok-" + account_id

    def account_id(self):
        return self._id

    def account_name(self):
        return self._id.lower() + "@x"

    def last_failure_transient(self):
        return False

    def interactive_token(self, hwnd):
        return None


def _load_app():
    app = object.__new__(App)
    app._exiting = False
    app._signed_in = True
    app._signed_out = False
    app._account_id = "A"
    app._accounts = (("A", "a@x"), ("B", "b@x"))
    app._accounts_version = 0
    app._account_lists = {"B": "LB"}
    app._next_account = None
    app._switching = False
    app._graph_account = "A"
    app._list_id = "LA"
    app._cal_gen = app._task_gen = 0
    app._cal_busy = app._task_busy = False
    app._have = app._tasks_ok = True
    app._hidden = set()
    app._g_gen = 0
    app._early_tasks_gen = None
    app._cal_cache = {}
    app._bounds = lambda: ("s", "e")
    app._calendar = _Card()
    app._todo = _Card()
    app._calendar.show_signing_in = app._todo.show_signing_in = lambda: None
    app._worker = _SyncWorker()
    app._graph = _Graph()
    app._google = type("G", (), {"refresh": None})()
    app._google_menu_state = lambda: None
    app._calendar.set_google = lambda state: None
    app._auth = _SwitchAuth()
    app._save = lambda: None
    app._raise_briefly = lambda focus=False: None
    app.pulled_lists = []
    app._pull = lambda token, start, end, hidden: ("ok", "cal-" + token, 200, None)

    def task_pull(token, list_id):
        app.pulled_lists.append((token, list_id))
        return "tasks-" + token, 200, None

    app._task_pull = task_pull
    app.finished = []
    app._finish_calendar = lambda gen, kind, loaded, *rest: app.finished.append(("cal", loaded))
    app._finish_tasks = lambda gen, loaded, *rest: app.finished.append(("tasks", loaded))
    app.account_refreshes = 0

    def refresh_accounts():
        app.account_refreshes += 1

    app._refresh_accounts = refresh_accounts
    return app


class LoadAccountTests(unittest.TestCase):
    def test_a_switch_load_uses_the_new_accounts_list_and_never_the_old_cache(self):
        app = _load_app()
        app._load("switch", clear=True, hwnd=0, with_tasks=True, account="B")
        self.assertEqual(app.pulled_lists, [("tok-B", "LB")])
        self.assertEqual(app._graph.cleared, 1)
        self.assertEqual(app._graph_account, "B")
        self.assertEqual(app.finished, [("cal", "cal-tok-B"), ("tasks", "tasks-tok-B")])
        self.assertEqual(app._account_id, "B")
        self.assertEqual(app._account_lists["A"], "LA")
        self.assertEqual(app._list_id, "LB")
        self.assertEqual(app.account_refreshes, 1)
        self.assertFalse(app._switching)

    def test_switching_back_before_adoption_still_drops_the_other_accounts_cache(self):
        """Graph may hold B's lists while the cards still show A: going back to A must
        not reuse them."""
        app = _load_app()
        app._graph_account = "B"
        app._load("switch", clear=True, hwnd=0, with_tasks=True, account="A")
        self.assertEqual(app._graph.cleared, 1)
        self.assertEqual(app.pulled_lists, [("tok-A", "LA")])

    def test_an_older_state_file_loads_the_saved_list_for_the_first_account(self):
        app = _load_app()
        app._account_id = None
        app._account_lists = {}
        app._list_id = "Chosen"
        app._auth._id = "X"
        app._auth.startup_token = lambda hwnd: "tok-X"
        app._load("startup", clear=True, hwnd=0, with_tasks=True)
        self.assertEqual(app.pulled_lists, [("tok-X", "Chosen")])
        self.assertEqual(app._list_id, "Chosen")

    def test_the_menu_check_moves_to_the_new_account_at_once(self):
        app = _load_app()
        app._load("switch", clear=True, hwnd=0, with_tasks=True, account="B")
        self.assertEqual(app._calendar.accounts[1], "B")

    def test_a_switch_to_an_account_that_needs_a_password_keeps_the_current_one(self):
        app = _load_app()
        tried = []

        def switch_to(account_id):
            tried.append(account_id)
            app._auth._id = account_id
            return None if account_id == "B" else "tok-" + account_id

        app._auth.switch_to = switch_to
        loads = []
        real_load = app._load

        def spy(mode, **kw):
            loads.append(mode)
            if mode == "switch":
                real_load(mode, **kw)

        app._load = spy
        app._load("switch", clear=True, hwnd=0, with_tasks=True, account="B")
        self.assertEqual(tried, ["B", "A"])
        self.assertEqual(loads, ["switch", "refresh"])
        self.assertEqual(app._account_id, "A")
        self.assertTrue(app._signed_in)

    def test_a_failed_switch_after_sign_out_stays_signed_out_on_restart(self):
        app = _load_app()
        written, patcher = _real_save(app)
        self.addCleanup(patcher.stop)
        app._calendar.origin = app._todo.origin = lambda: (0, 0)
        app._task_order = {}
        app._account_id = None
        app._next_account = "B"
        app._auth.switch_to = lambda account_id: None
        app._show_signed_out = lambda: setattr(app, "_signed_in", False)
        app._load("switch", clear=True, hwnd=0, with_tasks=True, account="B")
        self.assertEqual([(s.signed_out, s.account_id) for s in written], [(True, None)])

    def test_cancelled_add_account_reloads_the_current_account(self):
        app = _load_app()
        loads = []
        real_load = app._load

        def spy(mode, **kw):
            loads.append(mode)
            if mode == "add":
                real_load(mode, **kw)

        app._load = spy
        app._load("add", clear=True, hwnd=0, with_tasks=True)
        self.assertEqual(loads, ["add", "refresh"])
        self.assertEqual(app.pulled_lists, [])  # nothing loaded for a cancelled pick


if __name__ == "__main__":
    unittest.main()

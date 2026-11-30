"""Startup, the calendar card, and one worker for Graph."""

import gc
import os
import sys
import threading
import time
import tkinter as tk
from datetime import date, datetime, timedelta

from deskwidgets import config, log, schedule, sprites, state, theme, tray, winapi
from deskwidgets.auth import Auth
from deskwidgets.cards.calendar_card import CalendarCard
from deskwidgets.cards.todo_card import TodoCard
from deskwidgets.googlecal import Fetch, GoogleCal, calendar_wait, next_google, present
from deskwidgets.graph import Graph
from deskwidgets.model import apply_task_order, month_fetch_bounds_naive, next_wake, up_next_bounds_naive
from deskwidgets.worker import Worker


_EXIT_WRITE_WAIT_SEC = 3.0
# A copy started only for the Widgets board quits after this long with no widget on screen.
_HEADLESS_IDLE_MS = 10 * 60 * 1000
_WIDGET_ACTIONS = 10
_WIDGET_ACTION_WINDOW_SEC = 10.0


class App:
    def __init__(self, root, scale, background_launch=False, headless=False):
        self.root = root
        self.scale = scale
        self._background_launch = bool(background_launch or headless)
        # Started by COM for the Widgets board: no cards and no tray until the user opens us.
        self._headless = bool(headless)
        self._widgets = None
        self._widget_sent = {}
        self._widget_tokens = {}
        self._widget_events = None
        self._widget_tasks = None
        self._widget_list = ("", "")
        self._widget_tick_after = None
        self._widget_idle_after = None
        self._widget_actions = []
        self._widget_issuer = None
        self._widget_hidden = {}
        self._widget_day = date.today()
        self._widget_out = False
        self._graph = Graph()
        self._google = GoogleCal(self._graph.session)
        self._google_view = None
        self._google_connecting = False
        self._g_gen = 0
        self._outlook = None
        self._worker = Worker(self._schedule)
        self._generation = 0
        saved = state.load(state.path())
        self._layout = saved.layout
        self._glass = saved.glass
        self._state_path = state.path()
        self._hidden = set(saved.hidden_calendars)
        self._stacked = saved.stacked
        self._list_id = saved.list_id
        self._task_order = dict(saved.task_order)
        # Broker id of the account the cards show (no name or email), and each account's
        # To Do list.
        self._account_id = saved.account_id
        self._account_lists = dict(saved.account_lists)
        # [(account_id, name)] for the menu. Names live in memory only.
        self._accounts = ()
        self._accounts_version = 0  # bumped by Sign out: older account lists are dropped
        self._next_account = None  # account a Sign out is switching to (saved meanwhile)
        self._switching = False  # a switch load has not finished yet
        self._graph_account = None  # whose calendar and To Do lists Graph has cached (worker)
        self._auth = Auth(saved.account_id)
        self._calendar_shown = saved.show_calendar
        self._todo_shown = saved.show_todo
        restored_cards = False
        if not self._background_launch and not self._calendar_shown and not self._todo_shown:
            self._calendar_shown = True
            self._todo_shown = True
            restored_cards = True
        self._signed_out = saved.signed_out
        self._signed_in = False
        self._ready = False
        self._exiting = False
        self._cal_gen = 0
        self._task_gen = 0
        self._cal_busy = False
        self._task_busy = False
        self._cal_fails = 0
        self._task_fails = 0
        self._cal_at = None
        self._cal_range = None
        self._cal_cache = {}
        self._task_at = None
        self._tasks_updated = None
        self._edits = 0
        self._refresh_after = {"calendar": None, "tasks": None, "edit": None}
        self._settle_after = None
        self._trim_after = None
        self._startup_retry_after = None
        self._early_tasks_gen = None
        self._tray = None
        today = date.today()
        self._month = today.replace(day=1)
        self._have = False
        self._updated = None
        sprites.warm(scale)
        fonts = theme.Fonts(root, scale)
        margin = theme.px(theme.MARGIN, scale)
        stack = theme.px(theme.STACK_GAP, scale)
        width = theme.px(theme.CARD_WIDTH, scale)
        low = theme.UPNEXT_MIN if self._layout == "upnext" else theme.month_card_height(0)
        calendar_height = theme.px(low, scale)
        todo_height = theme.px(theme.todo_card_height(0), scale)
        left, top, right, _bottom = winapi.work_area()
        x = right - margin - width
        y = top + margin
        if saved.calendar and winapi.on_screen(saved.calendar[0], saved.calendar[1], width):
            x, y = saved.calendar
        elif not winapi.on_screen(x, y, width):
            x, y = left + margin, top + margin
        if (
            not self._stacked
            and saved.todo
            and winapi.on_screen(saved.todo[0], saved.todo[1], width)
        ):
            todo_origin = saved.todo
        else:
            todo_origin = (x, y + calendar_height + stack)
        self._calendar = CalendarCard(
            root,
            (width, calendar_height),
            (x, y),
            scale,
            self.exit,
            self.sign_in,
            on_prev=lambda: self._shift(-1),
            on_next=lambda: self._shift(1),
            on_switch=self._switch_layout,
            on_toggle=self._toggle,
            on_retry=self._retry,
            on_hide=self._hide_calendar,
            on_google=self._on_google_menu,
            on_today=self._jump_today,
            shown=self._calendar_shown and not self._headless,
            glass=self._glass,
            fonts=fonts,
        )
        self._calendar.note_month(today.year, today.month, today)
        self._calendar.note_layout(self._layout)
        self._todo = TodoCard(
            root,
            (width, todo_height),
            todo_origin,
            scale,
            self.exit,
            self.sign_in,
            on_retry=self._retry_tasks,
            on_pick=self._pick_list,
            on_add=self._add_task,
            on_rename=self._rename_task,
            on_complete=self._complete_task,
            on_remove=self._remove_task,
            on_hide=self._hide_todo,
            shown=self._todo_shown and not self._headless,
            glass=self._glass,
            fonts=fonts,
            on_important=self._set_task_importance,
            on_reorder=self._reorder_tasks,
        )
        self._calendar.on_moved = self._calendar_moved
        self._todo.on_moved = self._todo_moved
        self._calendar.on_height = self._follow_height
        self._tasks_ok = False
        self._origins = ((x, y), todo_origin)
        self._sizes = ((width, calendar_height), (width, todo_height))
        self._calendar.set_hidden(self._hidden)
        self._calendar._google_state_fn = self._google_menu_state
        self._calendar.set_google(self._google_menu_state())
        winapi.restack_desktop()
        if not self._headless:
            winapi.install_hook()  # the foreground hook only matters with cards on screen
            self._tray = self._make_tray()
        self._calendar.set_actions(
            self.refresh_calendar, self.sign_out, self._set_startup, self._set_glass, self._stack_cards
        )
        self._todo.set_actions(
            self.refresh_tasks, self.sign_out, self._set_startup, self._set_glass, self._stack_cards
        )
        for card in (self._calendar, self._todo):
            card.set_account_actions(self.add_account, self.switch_account)
        self._sync_stack_menu()
        self._apply_glass()
        self._calendar.bind("<FocusIn>", lambda event: self._on_focus("calendar", event))
        self._todo.bind("<FocusIn>", lambda event: self._on_focus("tasks", event))
        self._calendar.canvas.bind("<FocusIn>", lambda event: self._on_focus("calendar", event))
        self._todo.canvas.bind("<FocusIn>", lambda event: self._on_focus("tasks", event))
        self._todo.entry.bind("<FocusIn>", lambda event: self._on_focus("tasks", event))
        if restored_cards:
            self._save()

    def _make_tray(self):
        return tray.Tray(
            post=self._worker.post,
            on_show=self.show_cards,
            on_exit=self.exit,
            on_calendar=self._set_calendar_shown,
            on_todo=self._set_todo_shown,
            on_refresh=self._refresh_now,
            on_startup=self._set_startup,
            show_calendar=self._calendar_shown,
            show_todo=self._todo_shown,
            startup=winapi.starts_with_windows(),
            on_glass=self._set_glass,
            glass=self._glass,
        )

    def show_cards(self, quiet=False):
        """Show the cards the user left enabled, and lift them above other windows.

        `quiet` is a login launch: never take focus, and leave both cards hidden if the
        user hid them, exactly like a --startup launch of a fresh process.
        """
        if getattr(self, "_headless", False):
            # The user (or login) opened the app while it served only the Widgets board.
            self._headless = False
            self._cancel_widget_idle()
            winapi.install_hook()
            self._tray = self._make_tray()
        restored = False
        if not quiet and not self._calendar_shown and not self._todo_shown:
            self._calendar_shown = True
            self._todo_shown = True
            if self._tray is not None:
                self._tray.show_calendar = True
                self._tray.show_todo = True
            restored = True
        if self._calendar_shown:
            self._calendar.show_on_screen(self._origins[0], self._sizes[0])
        if self._todo_shown:
            if self._stacked:
                self._place_stacked_todo()
                self._remember()
            self._todo.show_on_screen(self._origins[1], self._sizes[1])
        if restored:
            self._save()
        self._raise_briefly(focus=not quiet)
        if restored and self._signed_in:
            now = time.monotonic()
            need_cal = schedule.focus_due(self._cal_at, now, config.FOCUS_REFRESH_SEC)
            need_tasks = not (self._edits or self._todo.has_pending_edit()) and schedule.focus_due(
                self._task_at, now, config.FOCUS_REFRESH_SEC
            )
            if need_cal or need_tasks:
                self._load(
                    "refresh",
                    clear=False,
                    hwnd=self._calendar.hwnd if need_cal else self._todo.hwnd,
                    with_tasks=need_tasks,
                    tasks_only=not need_cal,
                    background=True,
                )

    def _raise_briefly(self, focus=False):
        hwnds = []
        if self._calendar_shown:
            hwnds.append(self._calendar.hwnd)
        if self._todo_shown:
            hwnds.append(self._todo.hwnd)
        if not hwnds:
            return
        focused = winapi.lift_cards(hwnds, focus=focus)
        if self._settle_after is not None:
            self.root.after_cancel(self._settle_after)
            self._settle_after = None
        if not focused:
            self._settle_after = self.root.after(4000, self._settle_raised)

    def _settle_raised(self):
        self._settle_after = None
        if winapi.cards_have_foreground():
            # The foreground hook settles the cards once focus moves to another window;
            # polling here could keep waking the app for hours.
            return
        if self._calendar._over or self._todo._over:
            self._settle_after = self.root.after(1500, self._settle_raised)
            return
        winapi.settle_cards()

    def _hide_calendar(self):
        self._set_calendar_shown(False)

    def _hide_todo(self):
        self._set_todo_shown(False)

    def _set_calendar_shown(self, shown):
        self._calendar_shown = bool(shown)
        if self._tray is not None:
            self._tray.show_calendar = self._calendar_shown
        if self._calendar_shown:
            self._calendar.show_on_screen(self._origins[0], self._sizes[0])
            if self._stacked and self._todo_shown:
                self._place_stacked_todo()
                self._remember()
            self._save()
            self._raise_briefly(focus=True)
            if self._signed_in and schedule.focus_due(
                self._cal_at, time.monotonic(), config.FOCUS_REFRESH_SEC
            ):
                self._load("refresh", clear=False, hwnd=self._calendar.hwnd, background=True)
            return
        self._calendar.withdraw()
        self._save()
        winapi.restack_desktop()

    def _set_todo_shown(self, shown):
        self._todo_shown = bool(shown)
        if self._tray is not None:
            self._tray.show_todo = self._todo_shown
        if self._todo_shown:
            if self._stacked:
                self._place_stacked_todo()
                self._remember()
            self._todo.show_on_screen(self._origins[1], self._sizes[1])
            self._save()
            self._raise_briefly(focus=True)
            if (
                self._signed_in
                and not (self._edits or self._todo.has_pending_edit())
                and schedule.focus_due(self._task_at, time.monotonic(), config.FOCUS_REFRESH_SEC)
            ):
                self._load(
                    "refresh",
                    clear=False,
                    hwnd=self._todo.hwnd,
                    with_tasks=True,
                    tasks_only=True,
                    background=True,
                )
            return
        self._todo.withdraw()
        self._save()
        winapi.restack_desktop()

    def _refresh_now(self):
        if self._exiting:
            return
        if self._awaiting_first_sign_in():
            self._retry_startup()  # e.g. Refresh on a widget still waiting for the first sign-in
            return
        if not self._signed_in:
            return
        self._cal_cache.clear()
        self._graph.clear_cache()
        self._google.clear_cache()
        self._load("refresh", clear=False, hwnd=self._calendar.hwnd, with_tasks=True)

    def _set_glass(self, enabled):
        self._glass = bool(enabled)
        self._apply_glass()
        if self._tray is not None:
            self._tray.glass = self._glass
        self._save()

    def _apply_glass(self):
        for card in (self._calendar, self._todo):
            card.set_glass(self._glass)
            card.refresh_menu()

    def _set_startup(self, enabled):
        enabled = bool(enabled)
        try:
            actual = bool(winapi.set_starts_with_windows(enabled))
        except OSError:
            return
        if self._tray is not None:
            self._tray.startup = actual
        for card in (self._calendar, self._todo):
            card.refresh_menu()

    def _place_stacked_todo(self):
        gap = theme.px(theme.STACK_GAP, self.scale)
        x, y = self._calendar.origin()
        self._todo.move_to(x, y + self._calendar.height + gap)

    def follow_windows_theme(self):
        name = "light" if winapi.apps_use_light_theme() else "dark"
        if name == theme.current():
            return
        theme.apply(name)
        sprites.clear_cache()
        sprites.warm(self.scale)
        self._calendar.apply_theme()
        self._todo.apply_theme()
        winapi.restack_desktop()
        gc.collect()
        winapi.trim_working_set()

    def sign_in(self, card):
        """Opens the Windows account picker, so any account can be chosen."""
        self._load("interactive", clear=True, hwnd=card.hwnd, with_tasks=True)

    def add_account(self):
        """Menu "Add account...": the account picker; the chosen account becomes active."""
        if self._exiting:
            return
        if not self._signed_in:
            self.sign_in(self._calendar)
            return
        self._todo.commit_pending_delete()
        self._cancel_refresh()
        self._load("add", clear=True, hwnd=self._calendar.hwnd, with_tasks=True)

    def switch_account(self, account_id):
        """Show another signed-in account. Task writes already queued finish first:
        the worker runs jobs in order."""
        if self._exiting or not account_id:
            return
        if account_id == self._account_id and not self._switching:
            return
        if not any(known == account_id for known, _name in self._accounts):
            return
        self._todo.commit_pending_delete()
        self._start_switch(account_id)

    def sign_out(self):
        """Sign out the active account. Another signed-in account takes over; with none
        left, a restart stays signed out until Sign in is clicked."""
        gone = self._account_id
        if not gone and self._signed_in and self._accounts:
            # A switch after the last Sign out is still running: a second click must not
            # sign out the account being switched to.
            return
        # A delete in its undo window is sent while the account can still write.
        self._todo.commit_pending_delete()
        remaining = tuple((a, n) for a, n in self._accounts if a != gone)
        if gone:
            self._account_lists.pop(gone, None)
            # The account shown, not whatever the worker has active when the job runs
            # (a switch or Add account may be queued ahead of it).
            self._worker.submit(lambda: self._auth.sign_out(gone), lambda _value, _error: None)
        self._account_id = None
        self._list_id = None  # the signed-out account's list; the next account loads its own
        self._accounts = remaining
        self._accounts_version += 1
        self._push_accounts()
        if remaining:
            # Saved before the switch finishes: a restart in between resumes with that
            # account rather than the Windows default one.
            self._next_account = remaining[0][0]
            self._save()
            # Queued after the broker sign-out, so it runs once that finished.
            self._start_switch(remaining[0][0])
            return
        self._show_signed_out()
        self._signed_out = True
        self._next_account = None
        self._task_order.clear()
        self._save()

    def _start_switch(self, account_id):
        self._clear_account_view()
        self._switching = True
        # No name until the account's load says whose data is shown.
        self._calendar.set_session(True, None)
        self._todo.set_session(True, None)
        self._publish_widgets()
        self._load("switch", clear=True, hwnd=self._calendar.hwnd, with_tasks=True, account=account_id)

    def _push_accounts(self):
        for card in (self._calendar, self._todo):
            card.set_accounts(self._accounts, self._account_id)

    def _refresh_accounts(self):
        """Ask the broker which accounts this app can use (menu list), and forget the
        To Do list of accounts the broker no longer has."""
        version = self._accounts_version

        def done(value, error):
            if error or self._exiting or not isinstance(value, list):
                return
            if version != self._accounts_version:
                return  # a Sign out happened meanwhile: this list may still include it
            if self._signed_out or not self._signed_in:
                return
            self._accounts = tuple(value)
            self._push_accounts()
            known = {account_id for account_id, _name in value}
            stale = [account_id for account_id in self._account_lists if account_id not in known]
            for account_id in stale:
                del self._account_lists[account_id]
            if stale:
                self._save()

        self._worker.submit(self._auth.accounts, done)

    def _adopt_account(self, account_id, list_id):
        """The cards now show account_id with To Do list list_id (None: its default list).
        Keeps the previous account's list for when it is shown again. Returns True when
        the account changed."""
        if not account_id or account_id == self._account_id:
            return False
        if self._account_id and self._list_id:
            self._account_lists[self._account_id] = self._list_id
        self._account_id = account_id
        self._next_account = None
        self._list_id = list_id
        self._forget_shown()
        if not any(a == account_id for a, _n in self._accounts):
            self._accounts = self._accounts + ((account_id, None),)
        self._save()
        return True

    def refresh_calendar(self):
        if self._exiting or not self._signed_in:
            return
        self._cal_cache.clear()
        self._graph.clear_cache()
        self._google.clear_cache()
        self._load("refresh", clear=False, hwnd=self._calendar.hwnd)

    def refresh_tasks(self):
        if self._exiting or not self._signed_in:
            return
        self._graph.clear_task_lists()
        self._load("refresh", clear=False, hwnd=self._todo.hwnd, with_tasks=True, tasks_only=True)

    def start(self):
        if not self._background_launch:
            self._raise_briefly(focus=True)
        if not self._signed_out:
            self._load("startup", clear=True, hwnd=self._calendar.hwnd, with_tasks=True)
        self._ready = True
        self._trim_after = self.root.after(6000, self._trim_once)

    def _trim_once(self):
        self._trim_after = None
        if self._exiting:
            return
        gc.collect()
        winapi.trim_working_set()

    def exit(self):
        if self._exiting:
            return
        self._exiting = True
        if getattr(self, "_widgets", None) is not None:
            self._widgets.stop()  # no new COM activations into an exiting process
        self._cancel_refresh()
        if self._trim_after is not None:
            try:
                self.root.after_cancel(self._trim_after)
            except tk.TclError:
                pass
            self._trim_after = None
        if self._settle_after is not None:
            try:
                self.root.after_cancel(self._settle_after)
            except tk.TclError:
                pass
            self._settle_after = None
        try:
            # A delete still in its 5 s undo window is sent rather than lost.
            self._todo.commit_pending_delete()
        except Exception as exc:
            log.record(log.error_kind(exc))
        self._save()
        if self._tray is not None:
            try:
                self._tray.remove()
            except Exception as exc:
                log.record(type(exc).__name__)
            self._tray = None
        winapi.unhook()
        self._worker.shutdown()
        # Let queued task writes (add, complete, delete) reach Graph, but never hang exit.
        self._worker.join(_EXIT_WRITE_WAIT_SEC if self._edits else 0.2)
        try:
            self._graph.session.close()
        except Exception:
            pass
        try:
            self.root.quit()
        except tk.TclError:
            pass
        try:
            self.root.destroy()
        except tk.TclError:
            pass
        os._exit(0)

    def _shift(self, delta):
        month = self._month.month + delta
        year = self._month.year
        if month < 1:
            month, year = 12, year - 1
        elif month > 12:
            month, year = 1, year + 1
        self._layout = "month"
        self._month = date(year, month, 1)
        today = date.today()
        selected = today if (today.year, today.month) == (year, month) else self._month
        self._calendar.note_layout("month")
        self._calendar.note_month(year, month, selected)
        start, end = self._bounds()
        if self._restore_cached(start, end):
            return
        self._load("refresh", clear=True, hwnd=self._calendar.hwnd)

    def _switch_layout(self):
        """Up Next <-> month. Instant when the loaded or cached range covers the view."""
        self._layout = "upnext" if self._layout == "month" else "month"
        self._calendar.note_layout(self._layout)
        if self._layout == "month":
            today = date.today()
            self._month = today.replace(day=1)
            self._calendar.note_month(today.year, today.month, today)
        self._save()
        start, end = self._bounds()
        if self._restore_cached(start, end):
            return
        self._load("refresh", clear=False, hwnd=self._calendar.hwnd)

    def _jump_today(self):
        """Return to today's month and select today (instant when cached)."""
        today = date.today()
        self._month = today.replace(day=1)
        self._calendar.note_month(today.year, today.month, today)
        start, end = self._bounds()
        if self._restore_cached(start, end):
            return
        self._load("refresh", clear=False, hwnd=self._calendar.hwnd)

    def _toggle(self, calendar_id, shown):
        if shown:
            self._hidden.discard(calendar_id)
        else:
            self._hidden.add(calendar_id)
        self._cal_cache.clear()
        self._calendar.set_hidden(self._hidden)
        self._save()
        if shown:
            self._load("refresh", clear=False, hwnd=self._calendar.hwnd)
        elif getattr(self, "_widget_events", None) is not None:
            self._widget_events = tuple(e for e in self._widget_events if e.calendar_id != calendar_id)
            self._publish_widgets()

    def _retry(self):
        if self._awaiting_first_sign_in():
            self._retry_startup()
            return
        self._load("refresh", clear=not self._have, hwnd=self._calendar.hwnd, with_tasks=False)

    def _retry_tasks(self):
        if self._awaiting_first_sign_in():
            self._retry_startup()
            return
        self._load("refresh", clear=not self._tasks_ok, hwnd=self._todo.hwnd, with_tasks=True, tasks_only=True)

    def _awaiting_first_sign_in(self):
        return not self._signed_in and not self._signed_out and not self._exiting

    def _schedule_startup_retry(self):
        if self._startup_retry_after is not None:
            try:
                self.root.after_cancel(self._startup_retry_after)
            except tk.TclError:
                pass
        self._startup_retry_after = self.root.after(
            config.AUTH_RETRY_SEC * 1000, self._retry_startup
        )

    def _retry_startup(self):
        """Startup sign-in failed for a temporary reason (no network yet): try again quietly.

        Loads both cards, so whichever card's Retry was pressed, neither is left without data
        or a refresh timer.
        """
        if self._startup_retry_after is not None:
            try:
                self.root.after_cancel(self._startup_retry_after)
            except tk.TclError:
                pass
            self._startup_retry_after = None
        if not self._awaiting_first_sign_in():
            return
        self._load("startup", clear=True, hwnd=self._calendar.hwnd, with_tasks=True)

    def _pick_list(self, list_id):
        if list_id == self._list_id:
            return
        self._todo.commit_pending_delete()
        self._list_id = list_id
        self._save()
        self._todo.show_loading(True)
        self._load("refresh", clear=True, hwnd=self._todo.hwnd, with_tasks=True, tasks_only=True)

    def _load(
        self, mode, clear, hwnd, with_tasks=False, tasks_only=False, background=False, account=None
    ):
        """mode: startup, refresh, interactive (Sign in), add (Add account... while signed
        in; cancelling keeps the current account) or switch (to the known account)."""
        if self._exiting:
            return
        shown_account = self._account_id
        account_lists = dict(self._account_lists)
        shown_list = self._list_id
        do_cal = not tasks_only
        do_tasks = bool(with_tasks or tasks_only)
        if background:
            if do_cal and self._cal_busy:
                do_cal = False
            if do_tasks and self._task_busy:
                do_tasks = False
            if not do_cal and not do_tasks:
                return
        cal_gen = task_gen = None
        cal_bounds = None
        if do_cal:
            self._cal_gen += 1
            cal_gen = self._cal_gen
            self._cal_busy = True
            self._cal_at = time.monotonic()
            cal_bounds = self._bounds()
            if clear:
                self._outlook = None
                self._google_view = None
                self._cal_range = None
        if do_tasks:
            self._task_gen += 1
            task_gen = self._task_gen
            self._task_busy = True
            self._task_at = time.monotonic()
        picker = mode in ("interactive", "add")
        if picker:
            self._calendar.show_signing_in()
            self._todo.show_signing_in()
        else:
            if do_cal and (clear or not self._have):
                self._calendar.show_loading(clear)
            if do_tasks and (clear or not self._tasks_ok):
                self._todo.show_loading(clear)

        def work():
            if picker:
                token = self._auth.interactive_token(hwnd)
            elif mode == "startup":
                token = self._auth.startup_token(hwnd)
            elif mode == "switch":
                token = self._auth.switch_to(account)
                if not token and shown_account and not self._auth.last_failure_transient():
                    # The other account needs a password again: stay on the working one.
                    self._auth.switch_to(shown_account)
                    return ("keep",)
            else:
                token = self._auth.silent_token()
            if not token and mode == "add":
                # Picker cancelled or failed: the current account is still signed in.
                return ("keep",)
            account_now = self._auth.account_id()
            if account_now != self._graph_account:
                # Never reuse another account's cached calendar or To Do lists.
                self._graph.clear_cache()
                self._graph_account = account_now
            new_account = account_now != shown_account
            list_id = shown_list
            if new_account:
                # With no account shown yet (an older state.json has no account id), the
                # saved list is this account's. None opens the account's default list.
                fallback = shown_list if shown_account is None else None
                list_id = account_lists.get(account_now, fallback)
            if not token:
                if not picker and self._auth.last_failure_transient():
                    log.record("auth_retry")
                    return ("retry",)
                if mode == "refresh":
                    log.record("auth")
                return ("out",)
            name = self._auth.account_name()
            cal = None
            google = None
            if do_cal:
                start, end = cal_bounds
                hidden = set(self._hidden)
                pulled = self._pull(token, start, end, hidden)
                if pulled[0] == "out":
                    if self._auth.last_failure_transient():
                        log.record("auth_retry")
                        return ("retry",)
                    if mode == "refresh":
                        log.record("auth")
                    return ("out",)
                cal = pulled
                # Early partial results are skipped for a new account: done() must first
                # switch the remembered To Do list over to it.
                if pulled[0] == "ok" and pulled[1] is not None and self._google.refresh and not new_account:
                    # Show Outlook events right away instead of sitting on "Loading..." while Google fetches.
                    self._worker.post(
                        lambda _v, _e, g=cal_gen, n=name, ld=pulled[1], b=cal_bounds: self._show_partial_outlook(
                            g, n, ld, b
                        )
                    )
            tasks = None
            if do_tasks:
                task_load, task_status, task_retry = self._task_pull(token, list_id)
                if task_status == 401:
                    if self._auth.last_failure_transient():
                        log.record("auth_retry")
                        return ("retry",)
                    if mode == "refresh":
                        log.record("auth")
                    return ("out",)
                tasks = (task_load, task_status, task_retry)
                if do_cal and self._google.refresh and not new_account:
                    # Google comes next and can be slow: show the tasks now, not after it.
                    self._worker.post(
                        lambda _v, _e, g=task_gen, found=tasks: self._show_early_tasks(g, found)
                    )
            if do_cal and self._google.refresh:
                try:
                    google = self._google.fetch(start, end, hidden, reuse_list=True)
                except Exception:
                    log.record("google_error", 0)
                    google = Fetch("error")
            return ("in", name, cal, tasks, google, account_now, list_id)

        g_gen = self._g_gen

        def done(value, error):
            if self._exiting:
                return
            current_cal, current_task = self._load_current(do_cal, cal_gen, do_tasks, task_gen)
            if not current_cal and not current_task:
                return
            self._switching = False
            if error:
                # The worker already logged the error with its location.
                if current_cal:
                    self._finish_calendar(cal_gen, "err", None, clear, 0, None)
                if current_task:
                    self._finish_tasks(task_gen, None, 0, None)
                if picker:
                    self._raise_briefly(focus=True)
                return
            if value and value[0] == "keep":
                # Add account cancelled, or a switch failed: reload the account still in use.
                self._cal_busy = self._task_busy = False
                self._load("refresh", clear=True, hwnd=self._calendar.hwnd, with_tasks=True)
                self._raise_briefly(focus=True)
                return
            if value and value[0] == "retry":
                # Temporary sign-in failure: stay signed in and back off like any load error.
                if current_cal:
                    self._finish_calendar(cal_gen, "err", None, clear, 0, None)
                if current_task:
                    self._finish_tasks(task_gen, None, 0, None)
                if self._awaiting_first_sign_in():
                    self._schedule_startup_retry()
                return
            if not value or value[0] == "out":
                if current_cal:
                    self._cal_busy = False
                if current_task:
                    self._task_busy = False
                self._show_signed_out()
                if mode == "switch" and not self._account_id:
                    # The account left after Sign out can't sign in silently. Stay signed
                    # out across a restart instead of falling back to the Windows default.
                    self._signed_out = True
                    self._next_account = None
                    self._save()
                if picker:
                    self._raise_briefly(focus=True)
                return
            _tag, name, cal, tasks, google, account_now, list_id = value
            was_out = self._signed_out
            self._signed_in = True
            self._signed_out = False
            adopted = self._adopt_account(account_now, list_id)
            self._calendar.set_session(True, name)
            self._todo.set_session(True, name)
            if adopted:
                self._push_accounts()  # the menu's check mark follows at once
            if was_out and not adopted:
                self._save()
            if adopted or mode != "refresh":
                self._refresh_accounts()
            if current_cal:
                if g_gen == self._g_gen:
                    self._google_view = next_google(self._google_view, google, clear)
                    self._calendar.set_google(self._google_menu_state())
                    google_for_timer = google
                else:
                    google_for_timer = None
                if cal is None:
                    kind, loaded, status, retry = "err", None, 0, None
                else:
                    kind, loaded, status, retry = cal
                self._finish_calendar(
                    cal_gen, kind, loaded, clear, status, retry, google_for_timer, cal_bounds
                )
            if current_task and tasks is not None and self._early_tasks_gen != task_gen:
                task_load, status, retry = tasks
                self._finish_tasks(task_gen, task_load, status, retry)
            if adopted and not (do_cal and do_tasks):
                # The account changed under a partial load: reload the other card too.
                self._load(
                    "refresh", clear=True, hwnd=self._calendar.hwnd,
                    with_tasks=not do_tasks, tasks_only=not do_tasks,
                )
            if picker:
                self._raise_briefly(focus=True)

        self._worker.submit(work, done)

    def _show_calendar(self, kind, loaded, clear):
        if loaded is not None and kind in ("ok", "stale"):
            if kind == "ok":
                self._updated = datetime.now().astimezone()
            self._have = True
            when = self._updated or datetime.now().astimezone()
            self._calendar.show_data(
                loaded.calendars,
                loaded.events,
                when,
                kind == "stale",
                self._layout,
                self._hidden,
            )
            self._note_widget_events(loaded.events)
            return
        if self._have and not clear:
            self._calendar.show_offline(self._updated)
            return
        self._have = False
        self._calendar.show_error()

    def _show_tasks(self, task_load):
        if task_load is None:
            if self._tasks_ok:
                self._todo.show_offline(self._tasks_updated)
                return
            self._todo.show_error()
            return
        self._tasks_ok = True
        self._tasks_updated = datetime.now().astimezone()
        changed = task_load.list_id != self._list_id
        self._list_id = task_load.list_id
        saved_ids = self._task_order.get(task_load.list_id)
        ordered = apply_task_order(task_load.tasks, saved_ids)
        pruned = False
        if saved_ids:
            live = {task.id for task in task_load.tasks}
            kept = tuple(tid for tid in saved_ids if tid in live)
            if kept != saved_ids:
                if kept:
                    self._task_order[task_load.list_id] = kept
                else:
                    self._task_order.pop(task_load.list_id, None)
                pruned = True
        self._todo.set_has_custom_order(bool(self._task_order.get(task_load.list_id)))
        self._todo.show_tasks(task_load.lists, ordered, task_load.list_id)
        self._note_widget_tasks(task_load, ordered)
        if (changed and task_load.list_id) or pruned:
            self._save()

    def _reorder_tasks(self, list_id, ordered_ids):
        if not list_id:
            return
        if ordered_ids:
            self._task_order[list_id] = tuple(ordered_ids)
        else:
            self._task_order.pop(list_id, None)
        self._save()

    def _task_pull(self, token, list_id):
        loaded, status = self._graph.load_tasks(token, list_id, reuse_list=True)
        retry = getattr(self._graph, "retry_after", None)
        if status == 401:
            token = self._auth.silent_token(force_refresh=True)
            if not token:
                return None, 401, retry
            loaded, status = self._graph.load_tasks(token, list_id, reuse_list=True)
            retry = getattr(self._graph, "retry_after", None)
        return loaded, status, retry

    def _add_task(self, temp_id, title):
        list_id = self._list_id
        if not list_id:
            self._todo.drop(temp_id)
            self._todo.note("Couldn't save")
            return
        self._edits += 1

        def work():
            token = self._auth.silent_token()
            if not token:
                return ("out", temp_id, 0, None)
            status, task = self._graph.create_task(token, list_id, title)
            if status == 401:
                token = self._auth.silent_token(force_refresh=True)
                if not token:
                    return ("out", temp_id, 401, None)
                status, task = self._graph.create_task(token, list_id, title)
            return ("add", temp_id, status, task)

        def done(value, error):
            self._edits = max(0, self._edits - 1)
            if error or not value or value[0] == "out" or value[3] is None:
                self._todo.drop(temp_id)
                self._todo.note("Couldn't save")
                return
            follow = self._todo.swapped(value[1], value[3])
            if follow == "done":
                self._complete_task(value[3].id, True, list_id)
            elif follow == "drop":
                task = value[3]
                self._remove_task(task, 0, list_id)
            if self._edits == 0:
                self._arm("edit", config.EDIT_SETTLE_SEC)

        self._worker.submit(work, done)

    def _rename_task(self, task_id, title, previous):
        list_id = self._list_id
        self._edits += 1

        def work():
            token = self._auth.silent_token()
            if not token:
                return 0
            status = self._graph.update_task(token, list_id, task_id, {"title": title})
            if status == 401:
                token = self._auth.silent_token(force_refresh=True)
                if not token:
                    return 401
                status = self._graph.update_task(token, list_id, task_id, {"title": title})
            return status

        def done(value, error):
            self._edits = max(0, self._edits - 1)
            if error or not value or not _saved(value):
                self._todo.reject_rename(task_id, previous)
                self._todo.note("Couldn't save")
                return
            if self._edits == 0:
                self._arm("edit", config.EDIT_SETTLE_SEC)

        self._worker.submit(work, done)

    def _set_task_importance(self, task_id, important, previous):
        list_id = self._list_id
        if str(task_id).startswith("local-") or not list_id:
            return
        level = "high" if important else "normal"
        self._edits += 1

        def work():
            token = self._auth.silent_token()
            if not token:
                return 0
            status = self._graph.update_task(
                token, list_id, task_id, {"importance": level}
            )
            if status == 401:
                token = self._auth.silent_token(force_refresh=True)
                if not token:
                    return 401
                status = self._graph.update_task(
                    token, list_id, task_id, {"importance": level}
                )
            return status

        def done(value, error):
            self._edits = max(0, self._edits - 1)
            if error or not value or not _saved(value):
                self._todo.reject_important(task_id, previous)
                self._todo.note("Couldn't save")
                return
            if self._edits == 0:
                self._arm("edit", config.EDIT_SETTLE_SEC)

        self._worker.submit(work, done)

    def _complete_task(self, task_id, completed, list_id=None, from_widget=False):
        if str(task_id).startswith("local-"):
            return
        list_id = list_id or self._list_id
        status_name = "completed" if completed else "notStarted"
        if completed and not from_widget:
            self._widget_hide(task_id, list_id)  # the board follows the card at once
        self._edits += 1

        def work():
            token = self._auth.silent_token()
            if not token:
                return 0
            status = self._graph.update_task(
                token, list_id, task_id, {"status": status_name}
            )
            if status == 401:
                token = self._auth.silent_token(force_refresh=True)
                if not token:
                    return 401
                status = self._graph.update_task(
                    token, list_id, task_id, {"status": status_name}
                )
            return status

        def done(value, error):
            self._edits = max(0, self._edits - 1)
            failed = completed and (error or not value or not _saved(value))
            self._widget_completed(task_id, not failed)
            if failed:
                if not from_widget:
                    self._todo.fail_complete(task_id)
                return
            if self._edits == 0:
                self._arm("edit", config.EDIT_SETTLE_SEC)

        self._worker.submit(work, done)

    def _remove_task(self, task, index, list_id=None):
        if str(task.id).startswith("local-"):
            return
        list_id = list_id or self._list_id
        self._edits += 1

        def work():
            token = self._auth.silent_token()
            if not token:
                return 0
            status = self._graph.remove_task(token, list_id, task.id)
            if status == 401:
                token = self._auth.silent_token(force_refresh=True)
                if not token:
                    return 401
                status = self._graph.remove_task(token, list_id, task.id)
            return status

        def done(value, error):
            self._edits = max(0, self._edits - 1)
            if error or not value or value not in (200, 204):
                if list_id == self._list_id:
                    self._todo.restore(task, index)
                self._todo.note("Couldn't delete")
                return
            if self._edits == 0:
                self._arm("edit", config.EDIT_SETTLE_SEC)

        self._worker.submit(work, done)

    def _pull(self, token, start, end, hidden):
        loaded, status = self._graph.load(token, hidden, start, end)
        retry = getattr(self._graph, "retry_after", None)
        if status == 401:
            token = self._auth.silent_token(force_refresh=True)
            if not token:
                return "out", None, 401, retry
            loaded, status = self._graph.load(token, hidden, start, end)
            retry = getattr(self._graph, "retry_after", None)
        if loaded is None:
            return "err", None, status, retry
        shown = [item for item in loaded.calendars if item.id not in hidden]
        if shown and not loaded.events and len(loaded.failed) >= len(shown):
            return "err", None, status, retry
        return "ok", loaded, status, retry

    def _bounds(self):
        today = date.today()
        if self._layout == "upnext":
            return month_fetch_bounds_naive(today.year, today.month, today)
        return month_fetch_bounds_naive(self._month.year, self._month.month, today)

    def _covers_bounds(self, start, end):
        if not self._have or self._cal_range is None:
            return False
        loaded_start, loaded_end = self._cal_range
        return loaded_start <= start and loaded_end >= end

    def _restore_cached(self, start, end):
        """Show already-loaded or cached events for this range with zero network wait."""
        if self._covers_bounds(start, end):
            self._calendar.redraw()
            return True
        cache = getattr(self, "_cal_cache", None)
        if not cache:
            return False
        for (c_start, c_end), (outlook, google_view, updated) in list(cache.items()):
            if c_start <= start and c_end >= end:
                self._cal_gen += 1
                self._cal_busy = False
                self._outlook = outlook
                self._google_view = google_view
                self._cal_range = (c_start, c_end)
                self._updated = updated
                show_kind, view = present(outlook is not None, outlook, google_view)
                if view is not None:
                    self._show_calendar(show_kind, view, clear=False)
                    return True
        return False

    def _remember_range(self, bounds, outlook, google_view):
        if bounds is None or (outlook is None and google_view is None):
            return
        cache = getattr(self, "_cal_cache", None)
        if cache is None:
            return
        cache[bounds] = (outlook, google_view, self._updated or datetime.now().astimezone())
        while len(cache) > 6:
            oldest = next(iter(cache))
            cache.pop(oldest, None)

    def _show_early_tasks(self, gen, tasks):
        """Tasks that arrived before Google finished. Only for a session already signed in;
        a first sign-in waits for the whole load so the cards switch over together."""
        if gen != self._task_gen or not self._signed_in or self._exiting:
            return
        self._early_tasks_gen = gen
        task_load, status, retry = tasks
        self._finish_tasks(gen, task_load, status, retry)

    def _show_partial_outlook(self, gen, name, loaded, bounds):
        """Render Outlook events immediately while Google calendars finish loading."""
        if self._exiting or gen != self._cal_gen:
            return
        self._signed_in = True
        self._signed_out = False
        self._calendar.set_session(True, name)
        self._todo.set_session(True, name)
        self._outlook = loaded
        self._cal_range = bounds
        show_kind, view = present(True, self._outlook, self._google_view)
        self._show_calendar(show_kind, view, clear=False)


    def _load_current(self, do_cal, cal_gen, do_tasks, task_gen):
        """A load applies only while its generation is still the latest."""
        current_cal = bool(do_cal) and cal_gen == self._cal_gen
        current_task = bool(do_tasks) and task_gen == self._task_gen
        return current_cal, current_task

    def _show_signed_out(self):
        # An in-flight load must not finish and sign the cards back in.
        self._clear_account_view()
        self._signed_in = False
        self._calendar.set_session(False, None)
        self._todo.set_session(False, None)
        self._calendar.show_signed_out()
        self._todo.show_signed_out()
        self._widget_out = True
        self._publish_widgets()

    def _clear_account_view(self):
        """Drop everything shown for the current account (sign-out or account switch).
        In-flight loads become stale, so they never paint the old account's data."""
        self._cal_gen += 1
        self._task_gen += 1
        self._cal_busy = False
        self._task_busy = False
        if hasattr(self, "_graph"):
            self._graph.clear_cache()
        if hasattr(self, "_google"):
            self._google.clear_cache()
        self._cancel_refresh()
        self._forget_shown()

    def _forget_shown(self):
        """Nothing shown belongs to the next account: if its first load fails, the cards
        show an error rather than this data "offline", and the Widgets board drops it."""
        self._have = False
        self._tasks_ok = False
        self._cal_range = None
        if hasattr(self, "_cal_cache"):
            self._cal_cache.clear()
        self._widget_events = None
        self._widget_tasks = None

    def _on_focus(self, which, event):
        if not self._ready or self._exiting or not self._signed_in:
            return
        card = self._calendar if which == "calendar" else self._todo
        entry = getattr(card, "entry", None)
        if event.widget not in (card, card.canvas, entry):
            return
        if winapi.session_locked():
            return
        pending = self._edits or self._todo.has_pending_edit()
        if which != "calendar" and pending:
            return
        last = self._cal_at if which == "calendar" else self._task_at
        if not schedule.focus_due(last, time.monotonic(), config.FOCUS_REFRESH_SEC):
            return
        self._load(
            "refresh", clear=False, hwnd=card.hwnd,
            with_tasks=which != "calendar", tasks_only=which != "calendar", background=True,
        )

    def _tick_calendar(self):
        self._refresh_after["calendar"] = None
        self._timed("calendar")

    def _tick_tasks(self):
        self._refresh_after["tasks"] = None
        self._timed("tasks")

    def _tick_edit(self):
        self._refresh_after["edit"] = None
        self._timed("edit")

    def _timed(self, which):
        if self._exiting or not self._signed_in:
            return
        if which == "calendar" and not self._wants("calendar"):
            self._arm("calendar", config.CALENDAR_REFRESH_SEC)
            return
        if which == "tasks" and not self._wants("tasks"):
            self._arm("tasks", config.TASK_REFRESH_SEC)
            return
        if winapi.session_locked():
            interval = config.CALENDAR_REFRESH_SEC if which == "calendar" else config.TASK_REFRESH_SEC
            self._arm(which, interval)
            return
        if which != "calendar" and (self._edits or self._todo.has_pending_edit()):
            self._arm(which, config.EDIT_SETTLE_SEC)
            return
        tasks = which != "calendar"
        self._load(
            "refresh", clear=False,
            hwnd=self._todo.hwnd if tasks else self._calendar.hwnd,
            with_tasks=tasks, tasks_only=tasks, background=True,
        )

    def _arm(self, which, seconds):
        if self._exiting:
            return
        token = self._refresh_after.get(which)
        if token is not None:
            try:
                self.root.after_cancel(token)
            except tk.TclError:
                pass
        callback = {"calendar": self._tick_calendar, "tasks": self._tick_tasks, "edit": self._tick_edit}[which]
        self._refresh_after[which] = self.root.after(max(1, int(seconds * 1000)), callback)

    def _cancel_refresh(self):
        for which, token in list(self._refresh_after.items()):
            if token is None:
                continue
            try:
                self.root.after_cancel(token)
            except tk.TclError:
                pass
            self._refresh_after[which] = None

    def _finish_calendar(
        self, gen, kind, loaded, clear, status, retry_after, google=None, bounds=None
    ):
        if gen != self._cal_gen:
            return
        self._cal_busy = False
        self._cal_at = time.monotonic()
        outlook_ok = kind == "ok" and loaded is not None
        if outlook_ok:
            self._outlook = loaded
        elif clear:
            self._outlook = None
        try:
            show_kind, view = present(outlook_ok, self._outlook, self._google_view)
            if view is not None and show_kind in ("ok", "stale") and bounds is not None:
                self._cal_range = bounds
            self._show_calendar(show_kind, view, clear)
            if view is not None and show_kind in ("ok", "stale") and bounds is not None:
                self._remember_range(bounds, self._outlook, self._google_view)
        finally:
            # A drawing error must never stop the refresh timer.
            if self._signed_in and not self._exiting:
                delay, self._cal_fails = calendar_wait(
                    outlook_ok,
                    google,
                    self._cal_fails,
                    status,
                    retry_after,
                    config.CALENDAR_REFRESH_SEC,
                )
                self._arm("calendar", delay)

    def _finish_tasks(self, gen, loaded, status, retry_after):
        if gen != self._task_gen:
            return
        self._task_busy = False
        self._task_at = time.monotonic()
        ok = loaded is not None
        try:
            self._show_tasks(loaded)
        finally:
            # A drawing error must never stop the refresh timer.
            if self._signed_in and not self._exiting:
                delay, self._task_fails = schedule.next_delay(
                    ok, self._task_fails, status, retry_after, config.TASK_REFRESH_SEC
                )
                self._arm("tasks", delay)

    def _schedule(self, delay_ms, fn):
        self.root.after(delay_ms, fn)

    def _calendar_moved(self, dx, dy, finished):
        if self._stacked and (dx or dy):
            self._todo.nudge(dx, dy)
        if finished:
            self._remember()
            self._save()

    def _todo_moved(self, dx, dy, finished):
        if not finished:
            return
        self._stacked = False
        self._sync_stack_menu()
        self._remember()
        self._save()

    def _stack_cards(self):
        """Snap the To Do card back under the Calendar card and resume stacking."""
        self._stacked = True
        self._place_stacked_todo()
        self._sync_stack_menu()
        self._remember()
        self._save()
        winapi.restack_desktop()

    def _sync_stack_menu(self):
        can_stack = not self._stacked
        self._calendar.set_can_stack(can_stack)
        self._todo.set_can_stack(can_stack)

    def _follow_height(self):
        if not self._stacked:
            self._remember()
            return
        self._place_stacked_todo()
        self._remember()
        winapi.restack_desktop()

    def _remember(self):
        self._origins = (
            self._calendar.origin(),
            self._todo.origin(),
        )
        self._sizes = (
            (self._calendar.width, self._calendar.height),
            (self._todo.width, self._todo.height),
        )

    def _google_menu_state(self):
        return self._google.menu_state(self._google_connecting)

    def _on_google_menu(self):
        if self._exiting:
            return
        if self._google_connecting:
            self._google.cancel_connect()  # the sign-in thread ends and _connect_done resets
            return
        if self._google.refresh:
            self._disconnect_google()
            return
        self._connect_google()

    def _connect_google(self):
        if self._google.client() is None:
            self._calendar.set_google(None)
            return
        self._google_connecting = True
        self._calendar.set_google("connecting")
        if not self._google.start_connect(self._worker.post, self._connect_done):
            self._google_connecting = False
            self._calendar.set_google(self._google_menu_state())

    def _connect_done(self, token):
        """Tk thread. The browser thread only posted the refresh token, or None."""
        self._google_connecting = False
        if self._exiting:
            return
        if not isinstance(token, str) or not token:
            self._calendar.set_google(self._google_menu_state())
            return
        try:
            self._google.remember(token)
        except OSError:
            log.record("google_token", 0)
            self._calendar.set_google(self._google_menu_state())
            return
        self._g_gen += 1
        self._cal_cache.clear()
        self._calendar.set_google(self._google_menu_state())
        if self._signed_in:
            self._load("refresh", clear=False, hwnd=self._calendar.hwnd)

    def _disconnect_google(self):
        """Drop Google locally at once. Revocation runs on the worker and may fail."""
        self._g_gen += 1
        self._cal_cache.clear()
        token = self._google.refresh
        self._google.clear()
        self._google_view = None
        self._calendar.set_google(self._google_menu_state())
        self._calendar.drop_google()
        if token:
            self._worker.submit(lambda: self._google.revoke(token), lambda _value, _error: None)

    # ---- Widgets board ----------------------------------------------------------------

    def _wants(self, which):
        """Whether a timed refresh is worth it: a card is on screen, or a board widget is."""
        shown = getattr(self, "_calendar_shown" if which == "calendar" else "_todo_shown", True)
        if shown and not getattr(self, "_headless", False):
            return True
        host = getattr(self, "_widgets", None)
        if host is None:
            return False
        kinds = ("agenda", "month") if which == "calendar" else ("todo",)
        return any(widget.active and widget.kind in kinds for widget in host.widgets())

    def attach_widgets(self, host):
        """Called once from main() with the running provider, or None."""
        self._widgets = host
        if host is not None:
            from deskwidgets.widgetview import Tokens

            self._widget_issuer = Tokens()
        if self._headless:
            self._arm_widget_idle()

    def _widget(self, widget_id):
        for widget in self._widgets.widgets():
            if widget.id == widget_id:
                return widget
        return None

    def on_widget_event(self, kind, widget_id, verb=None, data=None):
        """Tk thread. Events come from widgethost on COM threads via Worker.post."""
        if self._exiting or self._widgets is None:
            return
        if kind in ("create", "activate", "recover", "resize"):
            # Recovered and resized widgets may be off screen: only visible ones get work.
            widget = self._widget(widget_id)
            if widget is not None and widget.active:
                self._publish_widget(widget, force=True)
                if kind != "resize":
                    self._follow_this_month()
                    self._refresh_for_widgets()
        elif kind == "action":
            self._widget_action(widget_id, verb, data)
        elif kind in ("deactivate", "delete"):
            self._widget_sent.pop(widget_id, None)
            if kind == "delete":
                self._widget_tokens.pop(widget_id, None)
        self._arm_widget_tick()
        if self._headless:
            # A copy started only for the board lives while some widget is on screen.
            if self._widgets.any_active():
                self._cancel_widget_idle()
            elif self._widget_idle_after is None:
                self._arm_widget_idle()

    def _refresh_for_widgets(self):
        """A widget came on screen: refresh only data older than its normal refresh interval,
        so opening the board doesn't start network work on every Win+W."""
        if not self._ready or not self._signed_in or winapi.session_locked():
            return
        now = time.monotonic()
        need_cal = not self._cal_busy and schedule.focus_due(self._cal_at, now, config.CALENDAR_REFRESH_SEC)
        need_tasks = (
            not self._task_busy
            and not (self._edits or self._todo.has_pending_edit())
            and schedule.focus_due(self._task_at, now, config.TASK_REFRESH_SEC)
        )
        if need_cal or need_tasks:
            self._load(
                "refresh",
                clear=False,
                hwnd=self._calendar.hwnd,
                with_tasks=need_tasks,
                tasks_only=not need_cal,
                background=True,
            )

    def _follow_this_month(self, rollover=False):
        """Point the card back at this month when nobody is looking at it, so the widgets'
        events keep loading. A card left on last month after midnight on the 1st follows too;
        a card the user is browsing on screen is left alone."""
        first = date.today().replace(day=1)
        if self._month == first:
            return
        previous = (first - timedelta(days=1)).replace(day=1)
        if (rollover and self._month == previous) or self._headless or not self._calendar_shown:
            self._jump_today()

    def _note_widget_events(self, events):
        """Keep events for the board only while they cover this month and Up Next."""
        if self._widgets is None:
            return
        today = date.today()
        wanted = month_fetch_bounds_naive(today.year, today.month, today)
        loaded = self._cal_range
        if loaded is None or loaded[0] > wanted[0] or loaded[1] < wanted[1]:
            return  # the user is browsing another month on the card
        hidden = set(self._hidden)
        self._widget_events = tuple(e for e in events if e.calendar_id not in hidden)
        self._publish_widgets()

    def _note_widget_tasks(self, task_load, ordered):
        if self._widgets is None:
            return
        name = ""
        for task_list in task_load.lists or ():
            if task_list.id == task_load.list_id:
                name = task_list.name
                break
        self._widget_list = (task_load.list_id or "", name)
        self._widget_tasks = tuple(ordered)
        self._publish_widgets()

    def _widget_snapshot(self):
        from deskwidgets.widgetview import Snapshot

        if self._signed_in:
            return Snapshot(
                "ready", self._widget_events, self._widget_tasks, self._widget_list[1], winapi.accent_colour()
            )
        # _widget_out: the last sign-in attempt ended signed out (cleared by signing in).
        if self._signed_out or self._widget_out:
            return Snapshot("signed_out")
        return Snapshot("loading")

    def _publish_widgets(self):
        host = getattr(self, "_widgets", None)
        if host is None or self._exiting:
            return
        snap = self._widget_snapshot()  # once per publish, not once per widget
        now = datetime.now().astimezone()
        for widget in host.widgets():
            if widget.active:
                self._publish_widget(widget, snap=snap, now=now)
        self._arm_widget_tick()

    def _publish_widget(self, widget, force=False, snap=None, now=None):
        from deskwidgets import widgetview

        try:
            template, data, tokens = widgetview.payload(
                widget.kind,
                widget.size,
                snap or self._widget_snapshot(),
                now or datetime.now().astimezone(),
                self._widget_issuer.issue,
            )
        except Exception as exc:
            log.record(log.error_kind(exc))
            return
        key = hash((template, data))
        self._widget_tokens[widget.id] = tokens
        if not force and self._widget_sent.get(widget.id) == key:
            return
        self._widget_sent[widget.id] = key
        self._widgets.update(widget.id, template, data)

    def _arm_widget_tick(self):
        """Re-render while a widget is visible: when an event starts or ends, and at midnight
        (dates and To Do due labels change then). No timer at all without a visible widget."""
        if self._widget_tick_after is not None:
            try:
                self.root.after_cancel(self._widget_tick_after)
            except tk.TclError:
                pass
            self._widget_tick_after = None
        host = self._widgets
        if host is None or self._exiting:
            return
        active = [w for w in host.widgets() if w.active]
        if not active:
            return
        calendar = any(w.kind != "todo" for w in active)
        now = datetime.now().astimezone()
        wake = next_wake(now, (self._widget_events or ()) if calendar else ())
        delay = max(1000, int((wake - now).total_seconds() * 1000) + 500)
        self._widget_tick_after = self.root.after(delay, self._widget_tick)

    def _widget_tick(self):
        self._widget_tick_after = None
        today = date.today()
        if today != self._widget_day:
            self._widget_day = today
            self._follow_this_month(rollover=True)
        self._publish_widgets()

    def _widget_action(self, widget_id, verb, data):
        from deskwidgets import links, widgetview

        now = time.monotonic()
        self._widget_actions = [t for t in self._widget_actions if now - t < _WIDGET_ACTION_WINDOW_SEC]
        if len(self._widget_actions) >= _WIDGET_ACTIONS:
            return  # a flood is dropped without writing the log each time
        self._widget_actions.append(now)
        parsed = widgetview.parse_action(verb, data)
        if parsed is None:
            log.record("widget_action_bad")
            return
        if winapi.session_locked():
            return  # act only for a signed-in, unlocked user
        verb, token = parsed
        tokens = self._widget_tokens.get(widget_id, {})
        if verb == "open_app":
            self.show_cards()
        elif verb == "open_calendar":
            links.open_in_app(None)
        elif verb == "open_todo":
            links.open_todo_app()
        elif verb == "refresh":
            self._refresh_now()
        elif verb == "open_event":
            if token.startswith("e") and token in tokens:
                links.open_in_app(tokens[token] or None)
        elif verb == "complete":
            task_id = tokens.get(token) if token.startswith("t") else None
            list_id = self._widget_list[0]
            if not task_id or not self._widget_hide(task_id, list_id):
                return  # only a task this widget showed, and still has
            self._complete_task(task_id, True, list_id=list_id, from_widget=True)

    def _widget_hide(self, task_id, list_id):
        """Take a task off the widgets at once while its completion is sent."""
        if getattr(self, "_widgets", None) is None or list_id != self._widget_list[0]:
            return False
        tasks = self._widget_tasks or ()
        for index, task in enumerate(tasks):
            if task.id == task_id:
                self._widget_hidden[task_id] = (index, task)
                self._widget_tasks = tasks[:index] + tasks[index + 1 :]
                self._publish_widgets()
                return True
        return False

    def _widget_completed(self, task_id, ok):
        """A completion finished. On failure the task comes back at once, even when a
        reload is not possible (signed out, offline)."""
        hidden = getattr(self, "_widget_hidden", {}).pop(task_id, None)
        if ok or hidden is None:
            return
        index, task = hidden
        tasks = list(self._widget_tasks or ())
        if all(t.id != task_id for t in tasks):
            tasks.insert(min(index, len(tasks)), task)
            self._widget_tasks = tuple(tasks)
            self._publish_widgets()
        self.refresh_tasks()

    def _arm_widget_idle(self):
        self._cancel_widget_idle()
        self._widget_idle_after = self.root.after(_HEADLESS_IDLE_MS, self._widget_idle)

    def _cancel_widget_idle(self):
        if self._widget_idle_after is not None:
            try:
                self.root.after_cancel(self._widget_idle_after)
            except tk.TclError:
                pass
            self._widget_idle_after = None

    def _widget_idle(self):
        self._widget_idle_after = None
        host = self._widgets
        if self._headless and (host is None or host.failed or not host.any_active()):
            self.exit()

    def _save(self):
        account_lists = dict(self._account_lists)
        if self._account_id and self._list_id:
            account_lists[self._account_id] = self._list_id
        # While Sign out switches to the next account, that account is the one to resume.
        saved_account = self._account_id or self._next_account
        try:
            state.save(
                self._state_path,
                state.State(
                    hidden_calendars=tuple(sorted(self._hidden)),
                    list_id=self._list_id,
                    stacked=self._stacked,
                    calendar=self._calendar.origin(),
                    todo=self._todo.origin(),
                    show_calendar=self._calendar_shown,
                    show_todo=self._todo_shown,
                    signed_out=self._signed_out,
                    layout=self._layout,
                    glass=self._glass,
                    task_order=self._task_order,
                    account_id=saved_account,
                    account_lists=account_lists,
                ),
            )
        except OSError:
            return


def _saved(status):
    return isinstance(status, int) and 200 <= status < 300


def _provider_launch(args):
    """COM started us for the Widgets board (packaged ExeServer arguments)."""
    return "--widget-provider" in args or any(a.lower() in ("-embedding", "/embedding") for a in args)


def main(argv=None):
    args = sys.argv[1:] if argv is None else list(argv)
    provider_launch = _provider_launch(args)
    background_launch = "--startup" in args or provider_launch
    holder = {"pending_show": False}
    holder_lock = threading.Lock()

    def on_show(quiet=False):
        with holder_lock:
            app = holder.get("app")
            if app is None:
                holder["pending_show"] = "quiet" if quiet else "show"
                return
        app._worker.post(lambda _value, _error: app.show_cards(quiet=quiet))

    if provider_launch and not winapi.is_packaged():
        return  # only a package has a COM registration to serve
    if not winapi.claim_instance(on_show, wake=not provider_launch, quiet="--startup" in args):
        return
    winapi.set_app_user_model_id()
    winapi.set_dpi_aware()
    scale = winapi.dpi_scale()
    theme.apply("light" if winapi.apps_use_light_theme() else "dark")
    root = tk.Tk()
    # Under pythonw stderr is None, so Tk's default report is lost. Log the type and line only.
    root.report_callback_exception = lambda _type, exc, _tb: log.record(log.error_kind(exc))
    root.withdraw()
    root.title("DeskWidgets")
    try:
        root.iconbitmap(winapi.icon_path())
    except tk.TclError:
        pass
    try:
        app = App(root, scale, background_launch=background_launch, headless=provider_launch)
    except Exception as exc:
        log.record(log.error_kind(exc))
        raise
    with holder_lock:
        holder["app"] = app
        pending_show = holder["pending_show"]
        holder["pending_show"] = False
    winapi.watch_personalize(
        lambda: app._worker.post(lambda _value, _error: app.follow_windows_theme())
    )
    if winapi.is_packaged():
        from deskwidgets import widgethost, widgetview

        def on_widget_event(kind, widget_id, verb, data):
            app._worker.post(lambda _value, _error: app.on_widget_event(kind, widget_id, verb, data))

        app.attach_widgets(widgethost.start(widgetview.KINDS, on_widget_event))
    root.after(0, app.start)
    if pending_show:
        root.after(0, lambda: app.show_cards(quiet=pending_show == "quiet"))
    root.mainloop()

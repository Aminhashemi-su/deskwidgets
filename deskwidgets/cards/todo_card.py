"""Microsoft To Do card. Task titles are drawn, never logged."""

from datetime import datetime
import tkinter as tk
import tkinter.font as tkfont

from deskwidgets import links, sprites, theme
from deskwidgets.cards.base import Card, _destroy_widget, _post_menu
from deskwidgets.model import Task, order_lists, order_tasks, task_due_label


class TodoCard(Card):
    def __init__(
        self,
        root,
        size,
        origin,
        scale,
        on_exit,
        on_sign_in,
        on_retry,
        on_pick,
        on_add,
        on_rename,
        on_complete,
        on_remove,
        on_hide,
        shown=True,
        glass=False,
        fonts=None,
        on_important=None,
        on_reorder=None,
    ):
        super().__init__(
            root,
            size,
            origin,
            on_exit,
            scale,
            layer=1,
            title="DeskWidgets To Do",
            shown=shown,
            glass=glass,
            fonts=fonts,
        )
        self._on_sign_in = on_sign_in
        self._on_retry = on_retry
        self._on_pick = on_pick
        self._on_add = on_add
        self._on_rename = on_rename
        self._on_complete = on_complete
        self._on_remove = on_remove
        self._on_hide = on_hide
        self._on_important = on_important
        self._on_reorder = on_reorder
        self._lists = []
        self._list_id = None
        self._tasks = []
        self._scroll = 0
        self._busy = False
        self._seen = False
        self._note = ""
        self._editing = None
        self._fading = {}
        self._timers = {}
        self._pending_done = set()
        self._deleted_local = set()  # temp ids deleted before Graph returned their real id
        self._doomed = None
        self._doom_timer = None
        self._dragging = None
        self._drag_scroll_timer = None
        self._drag_last_y = None
        self._has_custom_order = False
        self._order_dirty = False
        self._seq = 0
        self._entry_guard = False
        self._arm_timer = None
        self._row_slots = theme.TODO_MIN_ROWS
        self._chevron_id = None
        self._open_id = None
        self._open_pos = None
        self._list_vars = []
        self._list_menu = None
        self._task_menu = None
        self._menu_sig = None
        self._due_sig = None
        self._offline_at = None
        self._truncated = {}
        self._struck = tkfont.Font(font=self.fonts.pill_title)
        self._struck.configure(overstrike=True)
        self.entry = tk.Entry(
            self.canvas,
            relief="flat",
            highlightthickness=0,
            borderwidth=0,
            bg=theme.CARD,
            fg=theme.TEXT,
            insertbackground=theme.BLUE,
            font=self.fonts.task,
        )
        self.entry.bind("<Return>", self._commit_entry)
        self.entry.bind("<Escape>", self._cancel_entry)
        self.entry.bind("<FocusOut>", self._focus_out)
        self.bind("<Escape>", self._escape_drag)
        self.canvas.bind("<Escape>", self._escape_drag)
        self.bind("<MouseWheel>", self._wheel)
        self.canvas.bind("<MouseWheel>", self._wheel)
        self.entry.bind("<MouseWheel>", self._wheel)
        self.show_signed_out()

    def show_signed_out(self):
        self._stop_motions()
        self.mode = "out"
        self._seen = False
        self._busy = False
        self._lists = []
        self.redraw()
        self._rebuild_menu()

    def show_signing_in(self):
        self.mode = "signing"
        self.redraw()

    def show_loading(self, clear):
        if not self._seen:
            self.mode = "loading"
            self.redraw()
            return
        self._busy = True
        if clear:
            self._tasks = []
            self._scroll = 0
        self.mode = "data"
        self.redraw()

    def show_error(self):
        self._stop_motions()
        self.mode = "error"
        self._busy = False
        self.redraw()

    def show_offline(self, updated):
        self._offline_at = updated
        if self.mode == "data":
            self.redraw()

    def has_pending_edit(self):
        return (
            self._editing is not None
            or bool(self._fading)
            or bool(self._pending_done)
            or self._doomed is not None
            or self._dragging is not None
            or any(str(item.id).startswith("local-") for item in self._tasks)
        )

    def set_has_custom_order(self, active):
        self._has_custom_order = bool(active)

    def show_tasks(self, lists, tasks, list_id):
        next_lists = list(lists)
        next_tasks = list(tasks)
        if self._doomed is not None:
            # A refresh that lands during the 5 s undo window must not bring the task back.
            gone = self._doomed[0].id
            next_tasks = [task for task in next_tasks if task.id != gone]
        if list_id == self._list_id:
            # Tasks still being created are not on the server yet; keep showing them.
            pending = [item for item in self._tasks if str(item.id).startswith("local-")]
            if pending:
                next_tasks = pending + next_tasks
        now = _now()
        due_sig = tuple((task.id, task_due_label(task, now)) for task in next_tasks)
        unchanged = (
            self._seen
            and not self._busy
            and self.mode == "data"
            and not self._note
            and self._offline_at is None
            and self._lists == next_lists
            and self._tasks == next_tasks
            and self._list_id == list_id
            and self._due_sig == due_sig
        )
        self._seen = True
        self._busy = False
        self._note = ""
        self.mode = "data"
        self._offline_at = None
        if unchanged:
            return
        self._cancel_drag()
        self._lists = next_lists
        self._list_id = list_id
        self._tasks = next_tasks
        self._due_sig = due_sig
        self._row_slots = theme.todo_rows(len(self._tasks))
        self._scroll = min(self._scroll, self._max_scroll())
        self.redraw()
        sig = (self._signed_in, self._account_name, tuple(self._lists), self._list_id, self._can_stack)
        if sig != self._menu_sig:
            self._menu_sig = sig
            self._rebuild_menu()

    def note(self, text):
        self._note = text
        if self.mode == "data":
            self.redraw()

    def push_task(self, title):
        """Show a new task at the top before Graph has given it an id."""
        self._seq += 1
        task = Task(f"local-{self._seq}", title, None)
        self._tasks.insert(0, task)
        self._scroll = 0
        self._note = ""
        self.redraw()
        return task.id

    def swapped(self, temp_id, task):
        """Replace a local task with the saved one.

        Returns 'done' if it was completed meanwhile, 'drop' if it was deleted for good
        before Graph answered, else None.
        """
        if temp_id in self._deleted_local:
            self._deleted_local.discard(temp_id)
            self._tasks = [item for item in self._tasks if item.id != temp_id]
            self.redraw()
            return "drop"
        was_fading = temp_id in self._fading
        was_finished = temp_id in self._pending_done
        if was_fading:
            self._move_fade(temp_id, task.id)
        if was_finished:
            self._pending_done.discard(temp_id)
        self._tasks = [task if item.id == temp_id else item for item in self._tasks]
        if self._dragging is not None and self._dragging[0].id == temp_id:
            self._dragging = (task, self._dragging[1])
            if isinstance(self._payload, Task) and self._payload.id == temp_id:
                self._payload = task
        if self._doomed is not None and self._doomed[0].id == temp_id:
            # Still in its undo window: keep it there under the real id. Undo restores it;
            # otherwise _commit_delete sends one DELETE for the saved task.
            self._doomed = (task, self._doomed[1])
            self.redraw()
            return None
        if self._order_dirty and not (was_fading or was_finished):
            self._emit_order()
        self.redraw()
        return "done" if (was_fading or was_finished) else None

    def reject_rename(self, task_id, title):
        self._rename_local(task_id, title)
        self.redraw()

    def reject_important(self, task_id, important):
        self._set_important_local(task_id, important)
        self.redraw()

    def fail_complete(self, task_id):
        self._cancel_fade(task_id)
        self.note("Couldn't save")

    def drop(self, task_id):
        self._cancel_fade(task_id)
        self._pending_done.discard(task_id)
        self._deleted_local.discard(task_id)
        self._tasks = [item for item in self._tasks if item.id != task_id]
        if self._doomed is not None and self._doomed[0].id == task_id:
            self._clear_doom()
        self.redraw()

    def restore(self, task, index):
        if any(item.id == task.id for item in self._tasks):
            return
        self._tasks.insert(min(index, len(self._tasks)), task)
        self.redraw()

    def content_height(self):
        if self._busy or self.mode == "loading":
            return None
        if self.mode != "data":
            self._row_slots = theme.TODO_MIN_ROWS
            return self.s(theme.todo_card_height(0))
        self._row_slots = theme.todo_rows(len(self._tasks))
        return self.s(theme.todo_card_height(len(self._tasks)))

    def refresh_menu(self):
        self._rebuild_menu()

    def apply_theme(self):
        self.entry.configure(bg=theme.CARD, fg=theme.TEXT, insertbackground=theme.BLUE)
        super().apply_theme()
        self._rebuild_menu()

    def style_hot(self):
        self.canvas.delete("icon_hot")
        if self._open_id is not None:
            hot = self._hot == "openapp"
            self.canvas.itemconfigure(
                self._open_id, fill=theme.TEXT if hot else theme.MUTED
            )
            if hot and self._open_pos is not None:
                self.draw_icon_backdrop(self._open_id, self._open_pos[0], self._open_pos[1])
        if self._chevron_id is not None:
            self.canvas.itemconfigure(
                self._chevron_id,
                fill=theme.TEXT if self._hot == "lists" else theme.MUTED,
            )

    def draw(self):
        self._chevron_id = None
        self._open_id = None
        self._open_pos = None
        self._truncated = {}
        if self.mode in ("out", "signing"):
            self.draw_signed_out(
                theme.CHECKLIST,
                "Sign in to see your tasks",
                self.mode == "signing",
            )
            return
        if self.mode == "loading":
            self.canvas.create_text(
                self.width / 2,
                self.height / 2,
                text="Loading\u2026",
                font=self.fonts.time,
                fill=theme.MUTED,
            )
            return
        if self.mode == "error":
            self.draw_error("Couldn't load your tasks")
            return
        self._draw_title()
        self._draw_rows()
        self._draw_add()
        if self._doomed is not None:
            self._draw_pill()

    def activate(self, action, payload):
        if action == "signin":
            self._on_sign_in(self)
        elif action == "retry":
            self._on_retry()
        elif action == "lists":
            self._open_lists()
        elif action == "add":
            self._begin_add()
        elif action in ("check", "undo_complete"):
            self._toggle(payload)
        elif action == "star":
            self._toggle_important(payload)
        elif action == "row":
            if payload is not None and payload.id in self._fading:
                self._toggle(payload)
            else:
                self._begin_rename(payload)
        elif action == "close":
            self._delete(payload)
        elif action == "undo":
            self._undo_delete()
        elif action == "openapp":
            links.open_todo_app()
        elif action == "scroll_up":
            self._scroll_by(-2)
        elif action == "scroll_down":
            self._scroll_by(2)

    def before_press(self, action, _payload):
        if not self._editing:
            return False
        if action in ("entry", "scroll_up", "scroll_down"):
            return False
        kind = self._editing[0]
        self._cancel_entry()
        if action in ("check", "star", "close", "undo", "undo_complete", "lists", "openapp", "pin", "menu"):
            return False
        if kind == "add" and action == "row":
            return False
        return True

    def can_drag_item(self, action, payload):
        return (
            action == "row"
            and payload is not None
            and not self._editing
            and len(self._tasks) > 1
            and payload.id not in self._fading
        )

    def on_item_drag(self, event, _action, payload):
        if payload is None or payload not in self._tasks:
            return
        if self._dragging is None:
            self.hide_tooltip()
            self._hot = None
            self._hot_payload = None
            self._hot_key = (None, None)
            self._set_cursor("sb_v_double_arrow")
        self._drag_last_y = event.y
        target = self._drop_slot_for_y(event.y)
        self._update_drag_autoscroll(event.y)
        if self._dragging != (payload, target):
            self._dragging = (payload, target)
            self.redraw()

    def on_item_drop(self, event, _action, _payload):
        self._cancel_drag_scroll()
        drag = self._dragging
        self._dragging = None
        self._drag_last_y = None
        self._set_cursor("")
        if drag is not None:
            task, target = drag
            self._move_task(task, target)
        action, payload = self.hit_test(event.x, event.y)
        self._hot = action
        self._hot_payload = payload
        self._hot_key = self.hover_key(action, payload)
        self._set_cursor("hand2" if theme.hand_cursor(action) else "")
        self.redraw()

    def on_item_drag_cancel(self):
        self._cancel_drag(redraw=True)

    def hover_detail(self, action):
        return action in (
            "row", "check", "star", "close", "undo_complete", "add", "scroll_up", "scroll_down"
        )

    def hover_key(self, action, payload):
        if self.hover_detail(action):
            return (action, id(payload))
        return (action, None)

    def tooltip_for(self, action, payload):
        if action in ("row", "check") and not self._editing and self._dragging is None and payload is not None:
            return self._truncated.get(id(payload))
        return None

    def open_context(self, action, payload, event):
        if action not in ("row", "check", "star", "close") or payload is None:
            return False
        if payload.id in self._fading or str(payload.id).startswith("local-"):
            return False
        if self._task_menu is not None:
            _destroy_widget(self._task_menu)
        menu = tk.Menu(self, tearoff=0)
        menu.add_command(label="Rename", command=lambda t=payload: self._begin_rename(t))
        if self._on_important is not None:
            label = "Unmark important" if payload.important else "Mark important"
            menu.add_command(label=label, command=lambda t=payload: self._toggle_important(t))
        if len(self._tasks) > 1:
            try:
                idx = self._tasks.index(payload)
            except ValueError:
                idx = -1
            if idx >= 0:
                menu.add_separator()
                if idx > 0:
                    menu.add_command(label="Move up", command=lambda t=payload: self._move_task_by(t, -1))
                if idx < len(self._tasks) - 1:
                    menu.add_command(label="Move down", command=lambda t=payload: self._move_task_by(t, 1))
                if self._has_custom_order:
                    menu.add_command(label="Reset order", command=self._reset_order)
        menu.add_separator()
        menu.add_command(label="Delete", command=lambda t=payload: self._delete(t))
        self._task_menu = menu
        menu.tk_popup(event.x_root, event.y_root)
        menu.grab_release()
        return True

    def _draw_title(self):
        pad = self.s(16)
        mid = pad + self.s(22) / 2
        icon_box = self.s(22)
        icon_fill, icon_ink = theme.tag_colours(theme.BLUE, theme.CARD)
        self.draw_rounded_rect(
            pad, mid - icon_box / 2, icon_box, icon_box, self.s(6), icon_fill, theme.CARD
        )
        self.canvas.create_text(
            pad + icon_box / 2,
            mid,
            text=theme.CHECKLIST,
            font=self.fonts.icon12,
            fill=icon_ink,
        )
        title_x = pad + icon_box + self.s(8)
        name = self._list_name()
        now = _now()
        open_tasks = [task for task in self._tasks if task.id not in self._fading]
        open_count = len(open_tasks)
        has_urgent = any(task_due_label(task, now)[1] for task in open_tasks)
        count = str(open_count)
        badge_h = self.s(20)
        badge_w = max(badge_h + self.s(4), self.fonts.time.measure(count) + self.s(14))
        menu_x, _pin_x, _menu_y, size = self.chrome_centers()
        open_x = menu_x - size - self.s(8)
        self._open_id = self.canvas.create_text(
            open_x, mid, text=theme.OPEN_APP, font=self.fonts.icon13,
            fill=theme.TEXT if self._hot == "openapp" else theme.MUTED,
        )
        self._open_pos = (open_x, mid)
        half = size / 2 + self.s(4)
        self.add_hit(open_x - half, mid - half, open_x + half, mid + half, "openapp")
        badge_right = open_x - size / 2 - self.s(10)
        mark = theme.offline_text(getattr(self, "_offline_at", None))
        mark_w = self.fonts.small.measure(mark) + self.s(8) if mark else 0
        chevron = self.s(9)
        room = badge_right - badge_w - self.s(12) - mark_w - title_x - chevron - self.s(6)
        label = theme.fit_text(self.fonts.title, name, max(self.s(40), room))
        self.canvas.create_text(
            title_x, mid, text=label, anchor="w", font=self.fonts.title, fill=theme.TEXT
        )
        name_w = self.fonts.title.measure(label)
        self._chevron_id = self.canvas.create_text(
            title_x + name_w + self.s(6) + chevron / 2,
            mid,
            text=theme.CHEVRON_DOWN,
            font=self.fonts.icon9,
            fill=theme.TEXT if self._hot == "lists" else theme.MUTED,
        )
        self.add_hit(pad, pad, title_x + name_w + self.s(6) + chevron + self.s(4), pad + self.s(22), "lists")
        if open_count > 0:
            badge_colour = theme.RED if has_urgent else theme.BLUE
            badge_fill, badge_ink = theme.tag_colours(badge_colour, theme.CARD)
        else:
            badge_fill, badge_ink = theme.HOVER, theme.SECONDARY
        self.draw_rounded_rect(
            badge_right - badge_w, mid - badge_h / 2, badge_w, badge_h, badge_h // 2, badge_fill, theme.CARD
        )
        self.canvas.create_text(
            badge_right - badge_w / 2, mid, text=count, font=self.fonts.strong, fill=badge_ink
        )
        self.add_hit(badge_right - badge_w, mid - badge_h / 2, badge_right, mid + badge_h / 2, "openapp")
        if mark:
            self.canvas.create_text(
                badge_right - badge_w - self.s(8),
                mid,
                text=mark,
                anchor="e",
                font=self.fonts.small,
                fill=theme.MUTED,
            )

    def _draw_rows(self):
        top = self.s(theme.TODO_HEADER)
        if self._busy and not self._tasks:
            self.canvas.create_text(
                self.width / 2,
                top + self.s(theme.TODO_PILL) / 2,
                text="Loading\u2026",
                font=self.fonts.time,
                fill=theme.MUTED,
            )
            return
        if not self._tasks:
            cy = (top + self._add_top()) / 2
            cx = self.width / 2
            diam = self.s(28)
            badge_fill, badge_ink = theme.tag_colours(theme.BLUE, theme.CARD)
            circle = self.sprite(sprites.circle(diam, badge_fill, theme.CARD))
            self.canvas.create_image(cx, cy - self.s(13), image=circle)
            self.canvas.create_text(
                cx, cy - self.s(13), text=theme.CHECK, font=self.fonts.icon12, fill=badge_ink
            )
            self.canvas.create_text(
                cx,
                cy + self.s(14),
                text="All caught up",
                font=self.fonts.pill,
                fill=theme.SECONDARY,
            )
            return
        now = _now()
        cap = self._capacity()
        start = min(self._scroll, self._max_scroll())
        self._scroll = start
        visible = self._tasks[start:start + cap]
        for index, task in enumerate(visible):
            self._draw_row(task, top + index * self.s(theme.TODO_ROW), now)
        if self._dragging is not None:
            self._draw_drop_indicator(top, start, len(visible))
        total = len(self._tasks)
        if total > cap:
            self._draw_scrollbar(top, cap, total, start)
            self._draw_scroll_hint(top + cap * self.s(theme.TODO_ROW), start, total - (start + cap))

    def _draw_scrollbar(self, top, cap, total, start):
        """Thin 3 px scroll thumb in the right gutter when tasks exceed the visible window."""
        track_h = (cap - 1) * self.s(theme.TODO_ROW) + self.s(theme.TODO_PILL)
        thumb_w = self.s(3)
        thumb_h = max(self.s(20), int(round(track_h * cap / total)))
        max_scroll = max(1, total - cap)
        thumb_y = top + int(round((track_h - thumb_h) * (start / max_scroll)))
        x = self.width - self.s(8)
        self.draw_rounded_rect(x, thumb_y, thumb_w, thumb_h, max(1, thumb_w // 2), theme.MUTED, theme.CARD)

    def _draw_scroll_hint(self, top, above, below):
        """Clickable indicator showing hidden tasks above/below so older tasks never vanish silently."""
        height = self.s(theme.TODO_SCROLL_HINT)
        mid = top + height / 2 - self.s(2)
        if above > 0 and below > 0:
            up_text = f"\u2191 {above} above"
            down_text = f"\u2193 {below} more"
            gap = self.s(14)
            up_w = self.fonts.time.measure(up_text)
            down_w = self.fonts.time.measure(down_text)
            sep_w = self.fonts.time.measure("\u00b7")
            total_w = up_w + gap + sep_w + gap + down_w
            x = (self.width - total_w) / 2
            self.canvas.create_text(
                x, mid, text=up_text, anchor="w", font=self.fonts.time,
                fill=theme.TEXT if self._hot == "scroll_up" else theme.SECONDARY,
            )
            self.add_hit(x - self.s(6), top - self.s(2), x + up_w + self.s(6), top + height, "scroll_up")
            self.canvas.create_text(
                x + up_w + gap, mid, text="\u00b7", anchor="w", font=self.fonts.time, fill=theme.MUTED
            )
            dx = x + up_w + gap + sep_w + gap
            self.canvas.create_text(
                dx, mid, text=down_text, anchor="w", font=self.fonts.time,
                fill=theme.TEXT if self._hot == "scroll_down" else theme.SECONDARY,
            )
            self.add_hit(dx - self.s(6), top - self.s(2), dx + down_w + self.s(6), top + height, "scroll_down")
            return
        if below > 0:
            noun = "task" if below == 1 else "tasks"
            text = f"\u2193 {below} more {noun}"
            action = "scroll_down"
        else:
            noun = "task" if above == 1 else "tasks"
            text = f"\u2191 {above} {noun} above"
            action = "scroll_up"
        w = self.fonts.time.measure(text)
        cx = self.width / 2
        self.canvas.create_text(
            cx, mid, text=text, font=self.fonts.time,
            fill=theme.TEXT if self._hot == action else theme.SECONDARY,
        )
        self.add_hit(cx - w / 2 - self.s(10), top - self.s(2), cx + w / 2 + self.s(10), top + height, action)

    def _row_style(self, task, hot, fading, now, dragged=False):
        """(base, title_ink, detail_ink, accent, schedule_text) for one task pill."""
        schedule_text, urgent = task_due_label(task, now)
        if schedule_text and not fading:
            accent = theme.RED if urgent else theme.BLUE
            base, title_ink, detail_ink = theme.pill_colours(accent, hot and not dragged)
            if dragged:
                base = theme.mix(theme.CARD, base, 0.45)
                title_ink = theme.MUTED
                detail_ink = theme.MUTED
            return base, title_ink, detail_ink, accent, schedule_text
        base, _add = theme.task_colours(hot and not fading and not dragged)
        accent = theme.RED if (task.important and not fading) else None
        if accent is not None and not dragged:
            tint = 0.08 if theme.current() == "dark" else 0.05
            base = theme.mix(theme.RED, base, tint)
        if dragged:
            base = theme.mix(theme.CARD, base, 0.45)
            return base, theme.MUTED, theme.MUTED, accent, schedule_text
        return base, theme.TEXT, theme.SECONDARY, accent, schedule_text

    def _draw_row(self, task, top, now):
        """One task pill: tinted 2-line pill for time-sensitive tasks, clean neutral pill otherwise."""
        left = self.s(16)
        width = self.s(288)
        height = self.s(theme.TODO_PILL)
        mid = top + height / 2
        is_dragged = self._dragging is not None and self._dragging[0] is task
        hot = (
            self._dragging is None
            and self._hot in ("row", "check", "star", "close", "undo_complete")
            and self._hot_payload is task
        )
        fading = task.id in self._fading
        dark = theme.current() == "dark"
        base, title_ink, detail_ink, accent, schedule_text = self._row_style(
            task, hot, fading, now, dragged=is_dragged
        )
        self.draw_rounded_rect(left, top, width, height, self.s(6), base, theme.CARD)
        if accent is not None:
            bar_x = left + self.s(4)
            bar_fill = theme.mix(theme.CARD, accent, 0.50) if is_dragged else accent
            self.canvas.create_rectangle(
                bar_x, top + self.s(7), bar_x + self.s(3), top + height - self.s(7),
                fill=bar_fill, outline="", width=0,
            )
        if hot and not fading and not is_dragged and len(self._tasks) > 1:
            self._draw_grip(left + self.s(9), mid, base)
        text_x = left + self.s(41)
        right = left + width - self.s(10)
        # Cover the whole pill with "row" first so moving from title to check/star/close never hits a gap.
        self.add_hit(left, top, left + width, top + height, "row", task)
        box = self.s(17)
        cx = left + self.s(16) + box / 2
        if fading:
            image = self.sprite(sprites.circle(box, theme.BLUE, base))
            self.canvas.create_image(cx, mid, image=image)
            self.canvas.create_text(
                cx, mid, text=theme.CHECK, font=self.fonts.icon9, fill=theme.WHITE
            )
        else:
            hot_check = not is_dragged and self._hot == "check" and self._hot_payload is task
            if hot_check:
                fill_in = theme.mix(theme.BLUE, base, 0.16)
                image = self.sprite(
                    sprites.circle(box, fill_in, base, outline=theme.BLUE, width=1.5 * self.scale)
                )
                self.canvas.create_image(cx, mid, image=image)
                self.canvas.create_text(
                    cx, mid, text=theme.CHECK, font=self.fonts.icon9, fill=theme.BLUE
                )
            else:
                if is_dragged:
                    outline = theme.FAINT
                elif schedule_text:
                    outline = title_ink if hot else detail_ink
                else:
                    outline = theme.SECONDARY if hot else theme.MUTED
                image = self.sprite(
                    sprites.circle(box, base, base, outline=outline, width=1.5 * self.scale)
                )
                self.canvas.create_image(cx, mid, image=image)
        self.add_hit(left, top, text_x, top + height, "check", task)
        if fading:
            undo_text = "Undo"
            undo_w = self.fonts.strong.measure(undo_text)
            undo_ink = theme.UNDO if dark else theme.BLUE
            if self._hot == "undo_complete" and self._hot_payload is task:
                undo_ink = theme.TEXT if dark else theme.mix(theme.BLUE, "#000000", 0.25)
            self.canvas.create_text(
                right - self.s(2), mid, text=undo_text, anchor="e",
                font=self.fonts.strong, fill=undo_ink,
            )
            self.add_hit(right - undo_w - self.s(10), top, left + width, top + height, "undo_complete", task)
            text_right = right - undo_w - self.s(12)
            # Subtle shrinking 2 px countdown bar at the bottom edge of the fading pill.
            remaining = max(0.0, (5 - self._fading[task.id]) / 5.0)
            bar_left = left + self.s(6)
            bar_span = int(round((width - self.s(12)) * remaining))
            if bar_span > 0:
                bar_h = max(1, self.s(2))
                self.canvas.create_rectangle(
                    bar_left, top + height - bar_h, bar_left + bar_span, top + height,
                    fill=theme.BLUE, outline="", width=0,
                )
        elif hot:
            btn = self.s(24)
            circle_diam = self.s(22)
            close_cx = left + width - self.s(8) - btn / 2
            hot_close = self._hot == "close" and self._hot_payload is task
            if hot_close:
                close_bg = theme.mix(theme.RED, base, 0.22 if dark else 0.14)
                self.canvas.create_image(
                    close_cx, mid, image=self.sprite(sprites.circle(circle_diam, close_bg, base))
                )
                close_ink = theme.RED
            else:
                close_ink = detail_ink if schedule_text else theme.MUTED
            self.canvas.create_text(
                close_cx, mid, text=theme.CLOSE, font=self.fonts.icon10, fill=close_ink
            )
            close_left = close_cx - btn / 2 - self.s(1)
            self.add_hit(close_left, top, left + width, top + height, "close", task)
            can_star = self._on_important is not None and not str(task.id).startswith("local-")
            if can_star:
                star_cx = close_cx - btn - self.s(2)
                hot_star = self._hot == "star" and self._hot_payload is task
                if hot_star:
                    tint_src = theme.RED if task.important else theme.TEXT
                    star_bg = theme.mix(tint_src, base, 0.18 if dark else 0.10)
                    self.canvas.create_image(
                        star_cx, mid, image=self.sprite(sprites.circle(circle_diam, star_bg, base))
                    )
                star_glyph = theme.STAR_FILL if task.important else theme.STAR
                if task.important or hot_star:
                    star_ink = theme.RED if task.important else theme.TEXT
                else:
                    star_ink = detail_ink if schedule_text else theme.MUTED
                self.canvas.create_text(
                    star_cx, mid, text=star_glyph, font=self.fonts.icon12, fill=star_ink
                )
                star_left = star_cx - btn / 2 - self.s(2)
                self.add_hit(star_left, top, close_left, top + height, "star", task)
                text_right = star_left - self.s(4)
            else:
                text_right = close_left - self.s(6)
        else:
            if task.important and not is_dragged:
                star_ink = theme.mix(theme.RED, base, 0.82)
                self.canvas.create_text(
                    right - self.s(6), mid, text=theme.STAR_FILL, font=self.fonts.icon10, fill=star_ink
                )
                text_right = right - self.s(20)
            else:
                text_right = right - self.s(4)
        avail = max(self.s(24), text_right - text_x)
        if fading:
            amount = min(1.0, self._fading[task.id] / 4)
            red, green, blue = sprites.blend(amount, theme.MUTED, theme.TEXT)
            colour = f"#{red:02x}{green:02x}{blue:02x}"
            font = self._struck
        else:
            colour = title_ink
            font = self.fonts.pill_title
        title = theme.fit_text(font, task.title, avail)
        if title != task.title:
            self._truncated[id(task)] = (task.title, schedule_text, accent or theme.BLUE, top)
        if schedule_text:
            title_top, detail_top = theme.pill_text_tops(
                self.fonts.pill_title.metrics("linespace"), self.scale
            )
            self.canvas.create_text(
                text_x, top + title_top, text=title, anchor="nw", font=font, fill=colour
            )
            glyph = theme.CLOCK if task.remind_at is not None else theme.CALENDAR
            detail_h = self.fonts.time.metrics("linespace")
            icon_w = self.s(11)
            sub_colour = theme.MUTED if (fading or is_dragged) else detail_ink
            self.canvas.create_text(
                text_x + icon_w / 2,
                top + detail_top + detail_h / 2,
                text=glyph,
                font=self.fonts.icon10,
                fill=sub_colour,
            )
            sub_x = text_x + icon_w + self.s(4)
            detail = theme.fit_text(self.fonts.time, schedule_text, max(self.s(20), text_right - sub_x))
            self.canvas.create_text(
                sub_x, top + detail_top, text=detail, anchor="nw", font=self.fonts.time, fill=sub_colour
            )
        else:
            self.canvas.create_text(text_x, mid, text=title, anchor="w", font=font, fill=colour)

    def _draw_grip(self, x, mid, base):
        """Quiet 2x3 dot grip drawn only on hover to signal drag-to-reorder."""
        dot = max(1, int(round(1.5 * self.scale)))
        col_gap = self.s(3)
        row_gap = self.s(4)
        ink = theme.mix(theme.MUTED, base, 0.55)
        for col in (0, 1):
            dx = x + col * col_gap
            for row in (-1, 0, 1):
                dy = int(round(mid + row * row_gap - dot / 2))
                self.canvas.create_rectangle(dx, dy, dx + dot, dy + dot, fill=ink, outline="", width=0)

    def _draw_drop_indicator(self, top, start, visible_count):
        """Crisp blue insertion line with a 6 px circle cap between pills while dragging."""
        task, target = self._dragging
        try:
            src = self._tasks.index(task)
        except ValueError:
            return
        if target in (src, src + 1):
            return
        slot = target - start
        if slot < 0 or slot > visible_count:
            return
        left = self.s(16)
        width = self.s(288)
        step = self.s(theme.TODO_ROW)
        gap = self.s(theme.TODO_ROW - theme.TODO_PILL)
        if slot == 0:
            y = top - max(2, gap // 2)
        elif slot == visible_count:
            y = top + (visible_count - 1) * step + self.s(theme.TODO_PILL) + max(2, gap // 2)
        else:
            y = top + slot * step - gap / 2
        line_h = max(2, self.s(2))
        y1 = int(round(y - line_h / 2))
        dot_d = self.s(6)
        cap_x = left + self.s(6)
        self.canvas.create_rectangle(
            cap_x, y1, left + width - self.s(6), y1 + line_h,
            fill=theme.BLUE, outline="", width=0,
        )
        dot = self.sprite(sprites.circle(dot_d, theme.BLUE, theme.CARD))
        self.canvas.create_image(cap_x, y, image=dot)

    def _draw_add(self):
        top = self._add_top()
        left = self.s(16)
        height = self.s(theme.TODO_PILL)
        _pill, add_bg = theme.task_colours()
        adding = bool(self._editing and self._editing[0] == "add")
        hot_add = self._hot == "add" and not self._editing
        if adding:
            bg = theme.mix(theme.BLUE, add_bg, 0.10 if theme.current() == "dark" else 0.07)
        elif hot_add:
            bg = theme.mix(theme.TEXT, add_bg, 0.05)
        else:
            bg = add_bg
        self.draw_rounded_rect(left, top, self.s(288), height, self.s(6), bg, theme.CARD)
        text_x = left + self.s(41)
        if adding:
            bar_x = left + self.s(4)
            self.canvas.create_rectangle(
                bar_x, top + self.s(7), bar_x + self.s(3), top + height - self.s(7),
                fill=theme.BLUE, outline="", width=0,
            )
            self.canvas.create_text(
                left + self.s(16) + self.s(17) / 2,
                top + height / 2,
                text=theme.ADD,
                font=self.fonts.icon13,
                fill=theme.BLUE,
            )
            self._place_entry(top, bg, theme.TEXT, text_x, self.s(288) - self.s(41) - self.s(12))
        else:
            self.canvas.create_text(
                left + self.s(16) + self.s(17) / 2,
                top + height / 2,
                text=theme.ADD,
                font=self.fonts.icon13,
                fill=theme.BLUE if hot_add else theme.MUTED,
            )
            self.canvas.create_text(
                text_x,
                top + height / 2,
                text=self._note or "Add a task",
                anchor="w",
                font=self.fonts.task,
                fill=theme.TEXT if hot_add else (theme.SECONDARY if self._note else theme.MUTED),
            )
            self.add_hit(left, top, left + self.s(288), top + height, "add")
        if self._editing and self._editing[0] == "rename":
            task = self._task(self._editing[1])
            if task is not None:
                row = self._row_top(task)
                if row is not None:
                    base, title_ink, _detail, _accent, _sched = self._row_style(task, False, False, _now())
                    bar_x = left + self.s(4)
                    self.canvas.create_rectangle(
                        bar_x, row + self.s(7), bar_x + self.s(3), row + height - self.s(7),
                        fill=theme.BLUE, outline="", width=0,
                    )
                    self._place_entry(row, base, title_ink, text_x, self.s(288) - self.s(41) - self.s(12))

    def _draw_pill(self):
        """The undo toast, laid over the add row."""
        width = self.s(288)
        height = self.s(32)
        x = (self.width - width) / 2
        y = self._add_top() + (self.s(theme.TODO_PILL) - height) / 2
        _pill, add_bg = theme.task_colours()
        self.draw_rounded_rect(x, y, width, height, self.s(16), theme.TOAST, add_bg)
        self.canvas.create_text(
            x + self.s(16),
            y + height / 2,
            text="Task deleted",
            anchor="w",
            font=self.fonts.time,
            fill=theme.WHITE,
        )
        undo = "Undo"
        self.canvas.create_text(
            x + width - self.s(16),
            y + height / 2,
            text=undo,
            anchor="e",
            font=self.fonts.strong,
            fill=theme.UNDO,
        )
        undo_w = self.fonts.strong.measure(undo) + self.s(16)
        self.add_hit(x + width - undo_w - self.s(8), y, x + width, y + height, "undo")

    def _begin_add(self):
        self._cancel_arm()
        self._editing = ("add", None)
        self._entry_guard = True
        self.redraw()
        self.entry.delete(0, "end")
        self.entry.focus_force()
        self._arm_timer = self.after(200, self._arm_entry)

    def _begin_rename(self, task):
        if task.id in self._fading:
            return
        self._cancel_arm()
        self._editing = ("rename", task.id)
        self._entry_guard = True
        self.redraw()
        self.entry.delete(0, "end")
        self.entry.insert(0, task.title)
        self.entry.selection_range(0, "end")
        self.entry.focus_force()
        self._arm_timer = self.after(200, self._arm_entry)

    def _place_entry(self, row_top, background, foreground, x, width):
        line = self.fonts.task.metrics("linespace")
        y = row_top + max(0, (self.s(theme.TODO_PILL) - line) / 2)
        self.entry.configure(bg=background, fg=foreground)
        self.entry.place(x=x, y=y, width=width, height=line)

    def _cancel_arm(self):
        if self._arm_timer is not None:
            try:
                self.after_cancel(self._arm_timer)
            except tk.TclError:
                pass
            self._arm_timer = None

    def _arm_entry(self):
        self._arm_timer = None
        self._entry_guard = False

    def _commit_entry(self, _event):
        if not self._editing:
            return "break"
        text = self.entry.get().strip()
        kind, task_id = self._editing
        if kind == "add":
            if text:
                temp_id = self.push_task(text)
                self._on_add(temp_id, text)
                self.entry.delete(0, "end")
                self.entry.focus_set()
            return "break"
        previous = self._task_title(task_id)
        self._editing = None
        self.entry.place_forget()
        if text and text != previous:
            self._rename_local(task_id, text)
            self._on_rename(task_id, text, previous)
        self.redraw()
        return "break"

    def _cancel_entry(self, _event=None):
        self._cancel_arm()
        self._entry_guard = False
        if not self._editing:
            return "break"
        self._editing = None
        self.entry.place_forget()
        if self.mode == "data":
            self.redraw()
        return "break"

    def _focus_out(self, _event):
        if self._entry_guard or not self._editing:
            return
        self._cancel_entry()

    def _toggle(self, task):
        is_local = str(task.id).startswith("local-")
        if task.id in self._fading:
            self._cancel_fade(task.id)
            if not is_local:
                self._on_complete(task.id, False)
            self.redraw()
            return
        self._fading[task.id] = 0
        self._timers[task.id] = self.after(400, lambda i=task.id: self._step_fade(i, 1))
        if not is_local:
            self._on_complete(task.id, True)
        self.redraw()

    def _step_fade(self, task_id, step):
        if task_id not in self._fading:
            return
        if step >= 5:
            self._fading.pop(task_id, None)
            self._timers.pop(task_id, None)
            if str(task_id).startswith("local-"):
                self._pending_done.add(task_id)
            self._tasks = [item for item in self._tasks if item.id != task_id]
            self.redraw()
            return
        self._fading[task_id] = step
        self._timers[task_id] = self.after(400, lambda i=task_id, n=step + 1: self._step_fade(i, n))
        self.redraw()

    def _delete(self, task):
        if self._doomed is not None:
            self._commit_delete()
        index = next((i for i, item in enumerate(self._tasks) if item.id == task.id), 0)
        self._cancel_fade(task.id)
        self._tasks = [item for item in self._tasks if item.id != task.id]
        self._doomed = (task, index)
        self._doom_timer = self.after(5000, self._commit_delete)
        self.redraw()

    def _undo_delete(self):
        if self._doomed is None:
            return
        if self._doom_timer is not None:
            self.after_cancel(self._doom_timer)
            self._doom_timer = None
        task, index = self._doomed
        self._doomed = None
        if not any(item.id == task.id for item in self._tasks):
            self._tasks.insert(min(index, len(self._tasks)), task)
        self.redraw()

    def _commit_delete(self):
        if self._doomed is None:
            return
        task, index = self._doomed
        self._doomed = None
        if self._doom_timer is not None:
            self.after_cancel(self._doom_timer)
        self._doom_timer = None
        if str(task.id).startswith("local-"):
            self._deleted_local.add(task.id)
        else:
            self._on_remove(task, index)
        self.redraw()

    def commit_pending_delete(self):
        """Send a delete still in its undo window now (before a list switch or exit)."""
        self._commit_delete()

    def _wheel(self, event):
        self.hide_tooltip()
        if self.mode != "data" or self._max_scroll() == 0:
            return "break"
        if self._editing and self._editing[0] == "rename":
            self._cancel_entry()
        step = -1 if event.delta > 0 else 1
        self._scroll_by(step)
        return "break"

    def _scroll_by(self, step):
        target = min(self._max_scroll(), max(0, self._scroll + step))
        if target == self._scroll:
            return
        self._scroll = target
        self.redraw()

    def _open_lists(self):
        if not self._lists:
            return
        if self._list_menu is not None:
            _destroy_widget(self._list_menu)
        menu = tk.Menu(self, tearoff=0)
        self._fill_lists(menu)
        self._list_menu = menu
        x = self.winfo_rootx() + self.s(16)
        y = self.winfo_rooty() + self.s(40)
        self.after(10, lambda m=menu, px=x, py=y: _post_menu(m, px, py))

    def destroy(self):
        self._stop_motions()
        if self._list_menu is not None:
            _destroy_widget(self._list_menu)
            self._list_menu = None
        if self._task_menu is not None:
            _destroy_widget(self._task_menu)
            self._task_menu = None
        super().destroy()

    def _rebuild_menu(self):
        menu = tk.Menu(self, tearoff=0)
        self.add_refresh_and_pin(menu)
        if self._lists:
            picks = tk.Menu(menu, tearoff=0)
            self._fill_lists(picks)
            menu.add_cascade(label="Lists", menu=picks)
        if self._on_hide is not None:
            menu.add_command(label="Hide this card", command=self._on_hide)
        self.add_startup_and_account(menu)
        self.set_menu(menu)
        self._menu_sig = (
            self._signed_in,
            self._account_name,
            tuple(self._lists),
            self._list_id,
            self._can_stack,
        )

    def _fill_lists(self, menu):
        variables = []
        for item in order_lists(self._lists):
            var = tk.BooleanVar(master=self, value=item.id == self._list_id)
            variables.append(var)
            menu.add_checkbutton(
                label=item.name,
                variable=var,
                command=lambda list_id=item.id: self._on_pick(list_id),
            )
        self._list_vars = variables
        menu.variables = variables

    def _capacity(self):
        return self._row_slots

    def _add_top(self):
        return self.height - self.s(theme.TODO_BOTTOM) - self.s(theme.TODO_ADD)

    def _max_scroll(self):
        return max(0, len(self._tasks) - self._capacity())

    def _list_name(self):
        for item in self._lists:
            if item.id == self._list_id:
                return item.name
        return "To Do"

    def _task(self, task_id):
        for item in self._tasks:
            if item.id == task_id:
                return item
        return None

    def _task_title(self, task_id):
        task = self._task(task_id)
        return task.title if task else ""

    def _rename_local(self, task_id, title):
        self._tasks = [
            Task(item.id, title, item.due, item.important, item.remind_at) if item.id == task_id else item
            for item in self._tasks
        ]

    def _set_important_local(self, task_id, important):
        self._tasks = [
            Task(item.id, item.title, item.due, bool(important), item.remind_at)
            if item.id == task_id
            else item
            for item in self._tasks
        ]

    def _toggle_important(self, task):
        if self._on_important is None or str(task.id).startswith("local-"):
            return
        previous = bool(task.important)
        want = not previous
        self._set_important_local(task.id, want)
        self._on_important(task.id, want, previous)
        self.redraw()

    def _row_top(self, task):
        try:
            index = self._tasks.index(task) - self._scroll
        except ValueError:
            return None
        if index < 0 or index >= self._capacity():
            return None
        return self.s(theme.TODO_HEADER) + index * self.s(theme.TODO_ROW)

    def _move_fade(self, old_id, new_id):
        step = self._fading.pop(old_id, None)
        timer = self._timers.pop(old_id, None)
        if timer is not None:
            self.after_cancel(timer)
        if step is None:
            return
        self._fading[new_id] = step
        self._timers[new_id] = self.after(400, lambda i=new_id, n=step + 1: self._step_fade(i, n))

    def _cancel_fade(self, task_id):
        timer = self._timers.pop(task_id, None)
        if timer is not None:
            self.after_cancel(timer)
        self._fading.pop(task_id, None)

    def _clear_doom(self):
        if self._doom_timer is not None:
            self.after_cancel(self._doom_timer)
            self._doom_timer = None
        self._doomed = None

    def _drop_slot_for_y(self, y):
        top = self.s(theme.TODO_HEADER)
        step = self.s(theme.TODO_ROW)
        cap = self._capacity()
        visible_count = min(cap, max(0, len(self._tasks) - self._scroll))
        rel = (y - top) / step
        local_slot = max(0, min(visible_count, int(round(rel))))
        return self._scroll + local_slot

    def _update_drag_autoscroll(self, y):
        if self._max_scroll() <= 0:
            self._cancel_drag_scroll()
            return
        top = self.s(theme.TODO_HEADER)
        step = self.s(theme.TODO_ROW)
        visible_count = min(self._capacity(), max(0, len(self._tasks) - self._scroll))
        edge = self.s(12)
        direction = 0
        if y < top + edge and self._scroll > 0:
            direction = -1
        elif y > top + visible_count * step - edge and self._scroll < self._max_scroll():
            direction = 1
        if direction == 0:
            self._cancel_drag_scroll()
            return
        if self._drag_scroll_timer is None:
            self._drag_scroll_timer = self.after(260, lambda d=direction: self._step_drag_scroll(d))

    def _step_drag_scroll(self, direction):
        self._drag_scroll_timer = None
        if self._dragging is None:
            return
        target_scroll = min(self._max_scroll(), max(0, self._scroll + direction))
        if target_scroll == self._scroll:
            return
        self._scroll = target_scroll
        task, _old_slot = self._dragging
        y = self._drag_last_y if self._drag_last_y is not None else self.s(theme.TODO_HEADER)
        self._dragging = (task, self._drop_slot_for_y(y))
        self.redraw()
        self._update_drag_autoscroll(y)

    def _cancel_drag_scroll(self):
        if self._drag_scroll_timer is not None:
            try:
                self.after_cancel(self._drag_scroll_timer)
            except tk.TclError:
                pass
            self._drag_scroll_timer = None

    def _cancel_drag(self, redraw=False):
        self._cancel_drag_scroll()
        was = self._dragging is not None
        self._dragging = None
        self._drag_last_y = None
        if was:
            self._set_cursor("")
            if redraw and self.mode == "data":
                self.redraw()

    def _escape_drag(self, _event=None):
        if self._dragging is not None:
            self._item_dragging = False
            self._pressing = False
            self._cancel_drag(redraw=True)
            return "break"
        return None

    def _move_task(self, task, target_slot):
        try:
            src = self._tasks.index(task)
        except ValueError:
            return False
        dst = target_slot - 1 if target_slot > src else target_slot
        dst = max(0, min(len(self._tasks) - 1, dst))
        if dst == src:
            return False
        moved = self._tasks.pop(src)
        self._tasks.insert(dst, moved)
        self._emit_order()
        return True

    def _move_task_by(self, task, delta):
        try:
            src = self._tasks.index(task)
        except ValueError:
            return
        dst = max(0, min(len(self._tasks) - 1, src + delta))
        if dst == src:
            return
        moved = self._tasks.pop(src)
        self._tasks.insert(dst, moved)
        self._emit_order()
        self.redraw()

    def _reset_order(self):
        self._has_custom_order = False
        self._order_dirty = False
        self._tasks = order_tasks(self._tasks)
        self._scroll = 0
        if self._on_reorder is not None and self._list_id:
            self._on_reorder(self._list_id, None)
        self.redraw()

    def _emit_order(self):
        ids = [item.id for item in self._tasks if not str(item.id).startswith("local-")]
        self._has_custom_order = bool(ids)
        self._order_dirty = any(str(item.id).startswith("local-") for item in self._tasks)
        if self._on_reorder is not None and self._list_id and ids:
            self._on_reorder(self._list_id, tuple(ids))

    def _stop_motions(self):
        self.hide_tooltip()
        self._cancel_drag()
        self._cancel_entry()
        for task_id in list(self._timers):
            self._cancel_fade(task_id)
        self._pending_done.clear()
        self._deleted_local.clear()
        self._clear_doom()
        self._tasks = []


def _now():
    return datetime.now().astimezone()

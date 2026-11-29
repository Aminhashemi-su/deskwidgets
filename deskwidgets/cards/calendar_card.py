"""Calendar card: Up Next (the default) and month layouts. Subjects and places are drawn, never logged."""

import math
import tkinter as tk
from datetime import date, datetime, timedelta

from deskwidgets import links, sprites, theme
from deskwidgets.googlecal import is_google, menu_label
from deskwidgets.cards.base import Card, _destroy_widget
from deskwidgets.model import (
    MONTH_PILLS,
    MONTHS,
    MORE_COLOURS,
    UP_NEXT_PILLS,
    WEEKDAYS,
    event_phase,
    line_two,
    month_weeks,
    more_text,
    next_wake,
    persian_date,
    picked_items,
    place_rows,
    slice_rows,
    up_next_items,
)

_LETTERS = "MTWTFSS"


class CalendarCard(Card):
    def __init__(
        self,
        root,
        size,
        origin,
        scale,
        on_exit,
        on_sign_in,
        on_prev,
        on_next,
        on_switch,
        on_toggle,
        on_retry,
        on_hide=None,
        on_google=None,
        on_today=None,
        shown=True,
        glass=False,
        fonts=None,
    ):
        super().__init__(
            root,
            size,
            origin,
            on_exit,
            scale,
            layer=0,
            title="DeskWidgets Calendar",
            shown=shown,
            glass=glass,
            fonts=fonts,
        )
        self._on_sign_in = on_sign_in
        self._on_prev = on_prev
        self._on_next = on_next
        self._on_switch = on_switch
        self._on_toggle = on_toggle
        self._on_retry = on_retry
        self._on_hide = on_hide
        self._on_google = on_google
        self._on_today = on_today
        self._google_state = None
        today = date.today()
        self._year = today.year
        self._month_num = today.month
        self._selected = today
        self._layout = "upnext"
        self._events = []
        self._calendars = []
        self._hidden = set()
        self._checks = {}
        self._week_var = None
        self._week_numbers = False
        self._seen = False
        self._busy = False
        self._offline_at = None
        self._prev_id = None
        self._next_id = None
        self._switch_id = None
        self._open_id = None
        self._today_id = None
        self._hot_icons = {}
        self._menu_images = []
        self._rows = []
        self._scroll = 0
        self._scroll_info = (0, 0, 0, ())
        self._sb = None
        self._sb_drag = False
        self._truncated = {}
        self._moment = datetime.now().astimezone()
        self._wake = None
        self._wake_at = None
        self._event_menu = None
        self._menu_sig = None
        self._drawn_view = None
        self.bind_scroll((self, self.canvas), self._wheel)
        self.show_signed_out()

    def note_month(self, year, month, selected):
        self._year = year
        self._month_num = month
        self._selected = selected
        self._scroll = 0

    def note_layout(self, layout):
        self._layout = layout
        self._scroll = 0

    def select(self, day):
        self._selected = day
        self._scroll = 0
        if self.mode == "data" and self._layout == "month":
            self.redraw()

    def set_hidden(self, hidden):
        self._hidden = set(hidden)
        if self.mode == "data":
            self.redraw()

    def show_signed_out(self):
        self.mode = "out"
        self._seen = False
        self._busy = False
        self._offline_at = None
        self._rebuild_menu()
        self.redraw()

    def show_sign_in_failed(self):
        self.show_signed_out()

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
            self._events = []
        self.mode = "data"
        self.redraw()

    def show_error(self):
        self.mode = "error"
        self._busy = False
        self.redraw()

    def show_offline(self, updated):
        self._offline_at = updated
        if self.mode == "data":
            self.redraw()

    def show_data(self, calendars, events, updated, offline, layout, hidden):
        next_calendars = list(calendars)
        next_events = list(events)
        next_hidden = set(hidden)
        next_offline = updated if offline else None
        unchanged = (
            self._seen
            and not self._busy
            and self.mode == "data"
            and self._drawn_view == (layout, self._year, self._month_num, self._selected)
            and self._calendars == next_calendars
            and self._events == next_events
            and self._hidden == next_hidden
            and theme.offline_text(self._offline_at) == theme.offline_text(next_offline)
        )
        self._seen = True
        self._busy = False
        self.mode = "data"
        self._layout = layout
        self._offline_at = next_offline
        if unchanged:
            return
        self._calendars = next_calendars
        self._events = next_events
        self._hidden = next_hidden
        sig = (
            self._signed_in,
            self._account_name,
            self._google_state,
            tuple(self._calendars),
            frozenset(self._hidden),
            self._can_stack,
        )
        if sig != self._menu_sig:
            self._menu_sig = sig
            self._rebuild_menu()
        self.redraw()

    def content_height(self):
        if self._busy or self.mode == "loading":
            return None
        upnext = self._layout == "upnext"
        if self.mode != "data":
            return self.s(theme.UPNEXT_MIN if upnext else theme.MONTH_MIN)
        _placed, list_height = place_rows(self._rows, self.scale)
        if upnext:
            low, high = self.s(theme.UPNEXT_MIN), self.s(theme.UPNEXT_MAX)
            total = self._upnext_top() + list_height + self.s(16)
        else:
            low, high = self.s(theme.MONTH_MIN), self.s(theme.MONTH_MAX)
            total = self.s(theme.MONTH_HEADER) + list_height + self.s(theme.MONTH_BOTTOM)
        return max(low, min(high, total))

    def redraw(self):
        self._moment = datetime.now().astimezone()
        self._rows = self._list_rows() if self.mode == "data" else []
        super().redraw()
        self._drawn_view = (
            (self._layout, self._year, self._month_num, self._selected)
            if self.mode == "data"
            else None
        )
        self._arm_wake()

    def set_google(self, state):
        if state not in ("connect", "connecting", "reconnect", "disconnect"):
            state = None
        if state == self._google_state:
            return
        self._google_state = state
        self._menu_sig = None
        self._rebuild_menu()

    def drop_google(self):
        """Take Google calendars off the card. Outlook rows stay."""
        self._calendars = [item for item in self._calendars if not is_google(item.id)]
        self._events = [event for event in self._events if not is_google(event.calendar_id)]
        self._rebuild_menu()
        if self.mode == "data":
            self.redraw()

    def refresh_menu(self):
        ask = getattr(self, "_google_state_fn", None)
        if ask is not None:
            state = ask()
            if state not in ("connect", "connecting", "reconnect", "disconnect"):
                state = None
            self._google_state = state
        self._rebuild_menu()

    def apply_theme(self):
        super().apply_theme()
        self._rebuild_menu()

    def draw(self):
        self._prev_id = None
        self._next_id = None
        self._switch_id = None
        self._open_id = None
        self._today_id = None
        self._hot_icons = {}
        self._truncated = {}
        self._sb = None
        if self.mode in ("out", "signing"):
            self.draw_signed_out(
                theme.CALENDAR,
                "Sign in to see your calendar",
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
            self.draw_error("Couldn't load your calendar")
            return
        if self._layout == "month":
            self._draw_month()
        else:
            self._draw_upnext()

    def activate(self, action, payload):
        if action in ("title", "switch"):
            self._on_switch()
        elif action == "today":
            if self._on_today is not None:
                self._on_today()
            else:
                today = date.today()
                self._year, self._month_num, self._selected = today.year, today.month, today
                self._scroll = 0
                self.redraw()
        elif action == "prev":
            self._on_prev()
        elif action == "next":
            self._on_next()
        elif action == "day":
            self._selected = payload
            self._scroll = 0
            self.redraw()
        elif action == "signin":
            self._on_sign_in(self)
        elif action == "retry":
            self._on_retry()
        elif action == "event":
            links.open_in_app(payload.link)
        elif action in ("more", "openapp"):
            links.open_in_app(None)
        elif action == "scroll_up":
            self._scroll_by(-2)
        elif action == "scroll_down":
            self._scroll_by(2)

    def hover_detail(self, action):
        return action in ("event", "more", "scroll_up", "scroll_down", "day", "scrollbar")

    def hover_key(self, action, payload):
        if action == "day":
            return ("day", payload)
        if self.hover_detail(action):
            return (action, id(payload))
        return (action, None)

    def tooltip_for(self, action, payload):
        if action == "event" and payload is not None:
            return self._truncated.get(id(payload))
        return None

    def _wheel(self, step):
        self.hide_tooltip()
        if self.mode != "data":
            return
        above, below, _vis, _hidden = self._scroll_info
        if above == 0 and below == 0:
            return
        self._scroll_by(step)

    def _scroll_by(self, step):
        self._scroll_to(self._scroll + step)

    def _scroll_to(self, target):
        above, below, _vis, _hidden = self._scroll_info
        target = min(above + below, max(0, int(target)))
        if target == self._scroll:
            return
        self._scroll = target
        self.redraw()

    def _scroll_to_pointer(self, y):
        """Put the scrollbar thumb's centre under the pointer."""
        if self._sb is None:
            return
        top, track_h, thumb_h, span = self._sb
        room = track_h - thumb_h
        if room <= 0:
            return
        frac = min(1.0, max(0.0, (y - top - thumb_h / 2) / room))
        self._scroll_to(round(frac * span))

    def _press(self, event):
        if self._sb is not None and self.hit_test(event.x, event.y)[0] == "scrollbar":
            self.hide_tooltip()
            self._sb_drag = True
            self._scroll_to_pointer(event.y)
            return
        self._sb_drag = False
        super()._press(event)

    def _motion(self, event):
        if self._sb_drag:
            self._scroll_to_pointer(event.y)
            return
        super()._motion(event)

    def _release(self, event):
        if self._sb_drag:
            self._sb_drag = False
            self.redraw()
            return
        super()._release(event)

    def open_context(self, action, payload, event):
        if action != "event":
            return False
        if self._event_menu is not None:
            _destroy_widget(self._event_menu)
        menu = tk.Menu(self, tearoff=0)
        link = payload.link
        menu.add_command(label="Open in browser", command=lambda url=link: links.open_in_browser(url))
        self._event_menu = menu
        menu.tk_popup(event.x_root, event.y_root)
        menu.grab_release()
        return True

    def destroy(self):
        self._cancel_wake()
        if self._event_menu is not None:
            _destroy_widget(self._event_menu)
            self._event_menu = None
        super().destroy()

    def style_hot(self):
        self.canvas.delete("icon_hot")
        if self._prev_id is not None:
            self.canvas.itemconfigure(
                self._prev_id, fill=theme.TEXT if self._hot == "prev" else theme.MUTED
            )
        if self._next_id is not None:
            self.canvas.itemconfigure(
                self._next_id, fill=theme.TEXT if self._hot == "next" else theme.MUTED
            )
        if self._switch_id is not None:
            self.canvas.itemconfigure(
                self._switch_id, fill=theme.TEXT if self._hot == "switch" else theme.MUTED
            )
        if self._open_id is not None:
            self.canvas.itemconfigure(
                self._open_id, fill=theme.TEXT if self._hot == "openapp" else theme.MUTED
            )
        if self._today_id is not None:
            self.canvas.itemconfigure(
                self._today_id, fill=theme.TEXT if self._hot == "today" else theme.SECONDARY
            )
        icon = self._hot_icons.get(self._hot)
        if icon is not None:
            self.draw_icon_backdrop(icon[0], icon[1], icon[2])

    def _draw_month(self):
        self._draw_heading(with_chevrons=True)
        today = date.today()
        self._draw_month_meta(today)
        weeks = month_weeks(self._year, self._month_num)
        pad = self.s(16)
        panel_y = self.s(64)
        panel_w = self.s(288)
        panel_h = self.s(192)
        grid_bg = theme.mix(theme.HOVER, theme.CARD, 0.55) if theme.current() == "dark" else theme.HOVER
        self.draw_rounded_rect(pad, panel_y, panel_w, panel_h, self.s(10), grid_bg, theme.CARD)
        inset = self.s(6)
        gutter = self.s(20) if self._week_numbers else 0
        origin = pad + inset + gutter
        col_w = (panel_w - inset * 2 - gutter) / 7
        weekend_hdr = theme.mix(theme.RED, theme.SECONDARY, 0.55)
        for column, letter in enumerate(_LETTERS):
            self.canvas.create_text(
                origin + column * col_w + col_w / 2,
                self.s(70),
                text=letter,
                anchor="n",
                font=self.fonts.label,
                fill=weekend_hdr if column >= 5 else theme.SECONDARY,
            )
        hair_y = self.s(87)
        self.canvas.create_line(
            pad + self.s(10),
            hair_y,
            pad + panel_w - self.s(10),
            hair_y,
            fill=theme.mix(theme.HAIRLINE, grid_bg, 0.65),
            width=self.s(1),
        )
        day_dots = self._event_dots(weeks[0][1][0], weeks[-1][1][6])
        row_h = self.s(27)
        for row in range(6):
            top = self.s(90) + row * row_h
            if row >= len(weeks):
                continue
            number, days = weeks[row]
            if self._week_numbers:
                self.canvas.create_text(
                    pad + inset + gutter / 2,
                    top + row_h / 2,
                    text=str(number),
                    font=self.fonts.week,
                    fill=theme.MUTED,
                )
            for column, day in enumerate(days):
                left = origin + column * col_w
                self._draw_day(
                    day, left, top, col_w, row_h, today, day_dots.get(day, ()), grid_bg, column >= 5
                )
                self.add_hit(left, top, left + col_w, top + row_h, "day", day)
        self._draw_list(self.s(theme.MONTH_HEADER))

    def _draw_upnext(self):
        """Apple-style Up Next: weekday + week badge, big date, month + Persian badge, then event pills."""
        self._draw_heading(with_chevrons=False)
        today = date.today()
        pad = self.s(16)
        day_top, date_top, sub_top, _list_top = self._upnext_rows()
        day_name = WEEKDAYS[today.weekday()].upper()
        self.canvas.create_text(
            pad,
            day_top,
            text=day_name,
            anchor="nw",
            font=self.fonts.pill,
            fill=theme.RED,
        )
        day_w = self.fonts.pill.measure(day_name)
        day_mid = day_top + self.fonts.pill.metrics("linespace") / 2
        week_end = self._draw_chip(
            pad + day_w + self.s(8), day_mid, f"W{today.isocalendar()[1]}", self.fonts.label, self.s(18)
        )
        number = str(today.day)
        self.canvas.create_text(
            pad, date_top, text=number, anchor="nw", font=self.fonts.date, fill=theme.TEXT
        )
        right = max(week_end, pad + self.fonts.date.measure(number))
        self.add_hit(pad, day_top, right, sub_top, "switch")
        sub_mid = sub_top + self.fonts.event.metrics("linespace") / 2
        month_text = MONTHS[today.month]
        self.canvas.create_text(
            pad, sub_mid, text=month_text, anchor="w", font=self.fonts.event, fill=theme.SECONDARY
        )
        year_x = pad + self.fonts.event.measure(month_text)
        self.canvas.create_text(
            year_x, sub_mid, text=f" {today.year}", anchor="w", font=self.fonts.time, fill=theme.MUTED
        )
        self._draw_persian_chip(self.width - pad, sub_mid, today, self.s(20))
        self._draw_list(self._upnext_top())

    def _upnext_rows(self):
        """Tops of the weekday, the big date, the subtitle and the list (physical pixels)."""
        day_top = self.s(16)
        date_top = day_top + self.fonts.pill.metrics("linespace") - self.s(4)
        sub_top = date_top + self.fonts.date.metrics("ascent") + self.s(4)
        list_top = sub_top + self.s(20) + self.s(12)
        return day_top, date_top, sub_top, list_top

    def _upnext_top(self):
        return self._upnext_rows()[3]

    def _draw_month_meta(self, today):
        """Compact metadata row under the month title: today's short date + W-pill left, Persian pill right."""
        pad = self.s(16)
        mid = self.s(49)
        short = f"{WEEKDAYS[today.weekday()][:3]} {today.day} {MONTHS[today.month][:3]}"
        self._today_id = self.canvas.create_text(
            pad, mid, text=short, anchor="w", font=self.fonts.time,
            fill=theme.TEXT if self._hot == "today" else theme.SECONDARY,
        )
        short_w = self.fonts.time.measure(short)
        self.add_hit(pad - self.s(2), mid - self.s(9), pad + short_w + self.s(4), mid + self.s(9), "today")
        x = pad + short_w + self.s(8)
        self._draw_chip(x, mid, f"W{today.isocalendar()[1]}", self.fonts.label, self.s(18))
        self._draw_persian_chip(self.width - pad, mid, today, self.s(18))

    def _draw_chip(self, x, mid_y, text, font, height):
        """A clean neutral capsule starting at x. Returns its right edge."""
        pad_x = self.s(7)
        w = max(height, font.measure(text) + pad_x * 2)
        self.draw_rounded_rect(x, mid_y - height / 2, w, height, height // 2, theme.HOVER, theme.CARD)
        self.canvas.create_text(x + w / 2, mid_y, text=text, font=font, fill=theme.SECONDARY)
        return x + w

    def _draw_persian_chip(self, right_x, mid_y, today, height):
        """Right-aligned Persian date pill shaped cleanly with RLM in a Persian-capable font."""
        text = "\u200F" + persian_date(today)
        font = self.fonts.persian
        pad_x = self.s(9)
        w = font.measure(text) + pad_x * 2
        x = right_x - w
        self.draw_rounded_rect(x, mid_y - height / 2, w, height, height // 2, theme.HOVER, theme.CARD)
        self.canvas.create_text(x + w / 2, mid_y, text=text, font=font, fill=theme.SECONDARY)

    def _draw_heading(self, with_chevrons):
        pad = self.s(16)
        mid = pad + self.s(22) / 2
        if with_chevrons:
            icon_box = self.s(22)
            icon_fill, icon_ink = theme.tag_colours(theme.RED, theme.CARD)
            self.draw_rounded_rect(
                pad, mid - icon_box / 2, icon_box, icon_box, self.s(6), icon_fill, theme.CARD
            )
            self.canvas.create_text(
                pad + icon_box / 2, mid, text=theme.CALENDAR, font=self.fonts.icon12, fill=icon_ink
            )
            title_x = pad + icon_box + self.s(8)
            month = MONTHS[self._month_num]
            self.canvas.create_text(
                title_x, mid, text=month, anchor="w", font=self.fonts.title, fill=theme.TEXT
            )
            month_w = self.fonts.title.measure(month)
            year = " " + str(self._year)
            self.canvas.create_text(
                title_x + month_w,
                mid,
                text=year,
                anchor="w",
                font=self.fonts.year,
                fill=theme.SECONDARY,
            )
            title_w = month_w + self.fonts.year.measure(year)
            self.add_hit(pad, pad, title_x + title_w, pad + self.s(22), "title")
            self._draw_chevrons(mid)
            prev_left, _next_left, _menu_left, _pin_left, ch = self._tool_slots()
            switch_x = prev_left - self.s(12) - ch / 2
            self._switch_id = self.canvas.create_text(
                switch_x,
                mid,
                text=theme.UPNEXT,
                font=self.fonts.icon13,
                fill=theme.TEXT if self._hot == "switch" else theme.MUTED,
            )
            self._hot_icons["switch"] = (self._switch_id, switch_x, mid)
            half = ch / 2 + self.s(4)
            self.add_hit(switch_x - half, mid - half, switch_x + half, mid + half, "switch")
            if self._offline_at is not None:
                label = theme.offline_text(self._offline_at)
                self.canvas.create_text(
                    switch_x - ch / 2 - self.s(8), mid, text=label, anchor="e", font=self.fonts.small, fill=theme.MUTED
                )
            return
        # Up Next header tools: calendar-view toggle and open-in-Outlook icon, left of hover ... and pin.
        menu_x, _pin_x, _menu_y, size = self.chrome_centers()
        half = size / 2 + self.s(4)
        open_x = menu_x - size - self.s(8)
        switch_x = open_x - size - self.s(10)
        self._open_id = self.canvas.create_text(
            open_x, mid, text=theme.OPEN_APP, font=self.fonts.icon13,
            fill=theme.TEXT if self._hot == "openapp" else theme.MUTED,
        )
        self._hot_icons["openapp"] = (self._open_id, open_x, mid)
        self.add_hit(open_x - half, mid - half, open_x + half, mid + half, "openapp")
        self._switch_id = self.canvas.create_text(
            switch_x, mid, text=theme.CALENDAR, font=self.fonts.icon13,
            fill=theme.TEXT if self._hot == "switch" else theme.MUTED,
        )
        self._hot_icons["switch"] = (self._switch_id, switch_x, mid)
        self.add_hit(switch_x - half, mid - half, switch_x + half, mid + half, "switch")
        if self._offline_at is not None:
            label = theme.offline_text(self._offline_at)
            self.canvas.create_text(
                switch_x - size / 2 - self.s(8),
                mid,
                text=label,
                anchor="e",
                font=self.fonts.small,
                fill=theme.MUTED,
            )

    def _draw_chevrons(self, mid):
        prev_left, next_left, _menu_left, _pin_left, ch = self._tool_slots()
        prev_cx = prev_left + ch / 2
        next_cx = next_left + ch / 2
        self._prev_id = self.canvas.create_text(
            prev_cx,
            mid,
            text=theme.CHEVRON_LEFT,
            font=self.fonts.icon13,
            fill=theme.TEXT if self._hot == "prev" else theme.MUTED,
        )
        self._next_id = self.canvas.create_text(
            next_cx,
            mid,
            text=theme.CHEVRON_RIGHT,
            font=self.fonts.icon13,
            fill=theme.TEXT if self._hot == "next" else theme.MUTED,
        )
        self._hot_icons["prev"] = (self._prev_id, prev_cx, mid)
        self._hot_icons["next"] = (self._next_id, next_cx, mid)
        slack = self.s(4)
        self.add_hit(prev_left - slack, mid - ch, prev_left + ch + slack, mid + ch, "prev")
        self.add_hit(next_left - slack, mid - ch, next_left + ch + slack, mid + ch, "next")

    def _tool_slots(self):
        menu_x, pin_x, _mid, size = self.chrome_centers()
        menu_left = menu_x - size / 2
        pin_left = pin_x - size / 2
        next_left = menu_left - self.s(8) - size
        prev_left = next_left - self.s(14) - size
        return prev_left, next_left, menu_left, pin_left, size

    def _draw_day(self, day, left, top, col_w, row_h, today, dot_colours, grid_bg, weekend):
        cx = left + col_w / 2
        cy = top + row_h / 2
        number_font = self.fonts.day
        this_month = day.month == self._month_num
        if not this_month:
            fill = theme.FAINT
        elif weekend:
            fill = theme.SECONDARY
        else:
            fill = theme.TEXT
        dot_bg = grid_bg
        diam = self.s(25)
        hovered = self._hot == "day" and self._hot_payload == day
        if day == today:
            if day == self._selected:
                self._circle(diam, theme.RED, grid_bg, cx, cy)
                self.canvas.create_text(cx, cy, text=str(day.day), font=self.fonts.today, fill=theme.WHITE)
            else:
                ring_bg = theme.mix(theme.TEXT, grid_bg, 0.08) if hovered else grid_bg
                image = self.sprite(
                    sprites.circle(diam, ring_bg, grid_bg, outline=theme.RED, width=1.5 * self.scale)
                )
                self.canvas.create_image(cx, cy, image=image)
                self.canvas.create_text(cx, cy, text=str(day.day), font=self.fonts.today, fill=theme.RED)
            return
        if day == self._selected:
            sel_bg, sel_ink = theme.tag_colours(theme.BLUE, grid_bg)
            self._circle(diam, sel_bg, grid_bg, cx, cy)
            dot_bg = sel_bg
            fill = sel_ink
            number_font = self.fonts.today
        elif hovered:
            soft = theme.mix(theme.TEXT, grid_bg, 0.08)
            self._circle(diam, soft, grid_bg, cx, cy)
            dot_bg = soft
        num_y = cy - self.s(1) if dot_colours else cy
        self.canvas.create_text(cx, num_y, text=str(day.day), font=number_font, fill=fill)
        if not dot_colours:
            return
        dot = max(2, int(round(3.5 * self.scale)))
        gap = self.s(2)
        half = (number_font.metrics("ascent") + number_font.metrics("descent")) / 2
        dot_top = min(num_y + half + self.s(1), top + row_h - dot)
        shown = dot_colours[:3]
        total_w = len(shown) * dot + (len(shown) - 1) * gap
        start_x = cx - total_w / 2 + dot / 2
        for index, raw_colour in enumerate(shown):
            colour = raw_colour if this_month else theme.mix(raw_colour, dot_bg, 0.45)
            self._circle(dot, colour, dot_bg, start_x + index * (dot + gap), dot_top + dot / 2)

    def _circle(self, diameter, fill, bg, x, y):
        image = self.sprite(sprites.circle(diameter, fill, bg))
        self.canvas.create_image(x, y, image=image)

    def _event_dots(self, first, last):
        """Up to three event calendar colours per day in the visible grid."""
        dots = {}
        for event in self._visible_events():
            day = max(event.first_day, first)
            end = min(event.last_day, last)
            while day <= end:
                bucket = dots.setdefault(day, [])
                if len(bucket) < 3:
                    bucket.append(event.colour)
                day += timedelta(days=1)
        return dots

    def _list_rows(self):
        self._scroll_info = (0, 0, 0, ())
        if self._busy and not self._visible_events():
            return [("note", "Loading\u2026")]
        today = date.today()
        visible = self._visible_events()
        if self._layout == "upnext":
            full = up_next_items(visible, today, self._moment, limit=None, today_label=False)
            room = self.s(theme.UPNEXT_MAX) - self._upnext_top() - self.s(16)
            limit = UP_NEXT_PILLS
        else:
            if self._selected == today:
                full = up_next_items(visible, today, self._moment, limit=None)
            else:
                full = picked_items(visible, self._selected, limit=None)
            room = self.s(theme.MONTH_MAX) - self.s(theme.MONTH_HEADER) - self.s(theme.MONTH_BOTTOM)
            limit = MONTH_PILLS
        out, above, below, hidden = slice_rows(full, self._scroll, limit, room, self.scale)
        vis_events = sum(1 for row in out if row[0] == "event")
        self._scroll = above
        self._scroll_info = (above, below, vis_events, hidden)
        if above > 0 or below > 0:
            out.append(("scroll", above, below, hidden))
        return out

    def _draw_list(self, top):
        placed, _height = place_rows(self._rows, self.scale)
        pad = self.s(16)
        label_h = self.s(22)
        first_pill = None
        last_pill = None
        for row, y in placed:
            kind = row[0]
            at = top + y
            if kind == "label":
                self.canvas.create_text(
                    pad,
                    at + label_h,
                    text=row[1].upper(),
                    anchor="sw",
                    font=self.fonts.label,
                    fill=theme.SECONDARY,
                )
            elif kind == "note":
                colour = theme.MUTED if self._busy else theme.SECONDARY
                self.canvas.create_text(
                    pad, at + label_h / 2, text=row[1], anchor="w", font=self.fonts.event, fill=colour
                )
            elif kind == "event":
                if first_pill is None:
                    first_pill = at
                last_pill = at + self.s(theme.PILL_HEIGHT)
                self._draw_pill(row[1], row[2], at)
            elif kind == "scroll":
                self._draw_scroll_row(row, at)
            else:
                self._draw_more(row, at)
        above, below, vis_events, _hidden = self._scroll_info
        if (above > 0 or below > 0) and first_pill is not None and last_pill is not None:
            self._draw_scrollbar(first_pill, last_pill - first_pill, vis_events, above, above + vis_events + below)

    def _draw_scrollbar(self, top, track_h, visible, start, total):
        """Thin 3 px scroll thumb in the right gutter when events overflow the window."""
        if track_h <= 0 or total <= visible:
            return
        thumb_w = self.s(3)
        thumb_h = max(self.s(20), int(round(track_h * visible / total)))
        max_scroll = max(1, total - visible)
        thumb_y = top + int(round((track_h - thumb_h) * (start / max_scroll)))
        x = self.width - self.s(8)
        lit = self._sb_drag or self._hot == "scrollbar"
        self._sb = (top, track_h, thumb_h, total - visible)
        self.draw_rounded_rect(
            x, thumb_y, thumb_w, thumb_h, max(1, thumb_w // 2), theme.SECONDARY if lit else theme.MUTED, theme.CARD
        )
        # Wider than the thumb so it is easy to grab; the gutter is clear of the pills.
        self.add_hit(self.width - self.s(15), top, self.width, top + track_h, "scrollbar")

    def _draw_scroll_row(self, row, y):
        """Interactive busy-day scroll row showing remaining today/week events."""
        _kind, above, below, hidden = row
        height = self.s(22)
        mid = y + height / 2
        if above > 0 and below > 0:
            up_text = f"\u2191 {above} above"
            down_text = f"\u2193 {below} more"
            gap = self.s(12)
            up_w = self.fonts.time.measure(up_text)
            down_w = self.fonts.time.measure(down_text)
            sep_w = self.fonts.time.measure("\u00b7")
            total_w = up_w + gap + sep_w + gap + down_w
            x = (self.width - total_w) / 2
            self.canvas.create_text(
                x, mid, text=up_text, anchor="w", font=self.fonts.time,
                fill=theme.TEXT if self._hot == "scroll_up" else theme.SECONDARY,
            )
            self.add_hit(x - self.s(6), y, x + up_w + self.s(6), y + height, "scroll_up")
            self.canvas.create_text(
                x + up_w + gap, mid, text="\u00b7", anchor="w", font=self.fonts.time, fill=theme.MUTED
            )
            dx = x + up_w + gap + sep_w + gap
            self.canvas.create_text(
                dx, mid, text=down_text, anchor="w", font=self.fonts.time,
                fill=theme.TEXT if self._hot == "scroll_down" else theme.SECONDARY,
            )
            self.add_hit(dx - self.s(6), y, dx + down_w + self.s(6), y + height, "scroll_down")
            return
        if below > 0:
            colours = []
            for ev_row in hidden:
                if ev_row[1].colour not in colours:
                    colours.append(ev_row[1].colour)
            colours = colours[:MORE_COLOURS]
            x = self.s(16) + self.s(6)
            bar_h = self.s(12)
            for colour in colours:
                self.canvas.create_rectangle(
                    x, mid - bar_h / 2, x + self.s(3), mid + bar_h / 2, fill=colour, outline="", width=0
                )
                x += self.s(3) + self.s(2)
            if colours:
                x += self.s(4)
            today = date.today()
            this_week = self._layout == "upnext" or self._selected == today
            today_below = sum(1 for ev_row in hidden if ev_row[2] == today)
            if this_week and today_below > 0:
                later = below - today_below
                if later > 0:
                    label = f"\u2193 {today_below} more today \u00b7 {later} later"
                else:
                    label = f"\u2193 {today_below} more today"
            else:
                label = f"\u2193 {more_text(below, this_week)}"
            self.canvas.create_text(
                x, mid, text=label, anchor="w", font=self.fonts.time,
                fill=theme.TEXT if self._hot == "scroll_down" else theme.SECONDARY,
            )
            self.add_hit(self.s(16), y, self.s(16) + self.s(288), y + height, "scroll_down")
            return
        noun = "event" if above == 1 else "events"
        label = f"\u2191 {above} {noun} above"
        w = self.fonts.time.measure(label)
        cx = self.width / 2
        self.canvas.create_text(
            cx, mid, text=label, font=self.fonts.time,
            fill=theme.TEXT if self._hot == "scroll_up" else theme.SECONDARY,
        )
        self.add_hit(cx - w / 2 - self.s(10), y, cx + w / 2 + self.s(10), y + height, "scroll_up")

    def _arm_wake(self):
        """One timer for the next start, end, or midnight. Hover redraws keep it."""
        if self.mode != "data":
            self._cancel_wake()
            return
        when = next_wake(self._moment, self._visible_events())
        if self._wake is not None and self._wake_at == when:
            return
        self._cancel_wake()
        delay = (when - self._moment).total_seconds()
        self._wake_at = when
        self._wake = self.after(max(1, math.ceil(delay * 1000)), self._on_wake)

    def _on_wake(self):
        self._wake = None
        self._wake_at = None
        if self.mode == "data":
            self.redraw()

    def _cancel_wake(self):
        if self._wake is None:
            return
        try:
            self.after_cancel(self._wake)
        except tk.TclError:
            pass
        self._wake = None
        self._wake_at = None

    def _draw_pill(self, event, day, y):
        """A tinted rounded pill: colour bar, semibold title, then time and place."""
        left = self.s(16)
        width = self.s(theme.PILL_WIDTH)
        height = self.s(theme.PILL_HEIGHT)
        hot = self._hot == "event" and self._hot_payload is event
        if event_phase(event, self._moment) == "finished":
            background = theme.mix(theme.FAINT, theme.HOVER, 0.35) if hot else theme.HOVER
            bar = theme.FAINT
            title_colour = detail_colour = theme.SECONDARY
        else:
            background, title_colour, detail_colour = theme.pill_colours(event.colour, hot)
            bar = event.colour
        self.draw_rounded_rect(left, y, width, height, self.s(theme.PILL_RADIUS), background, theme.CARD)
        bar_x = left + self.s(6)
        self.canvas.create_rectangle(
            bar_x, y + self.s(7), bar_x + self.s(3), y + height - self.s(7), fill=bar, outline="", width=0
        )
        text_x = left + self.s(15)
        room = left + width - self.s(10) - text_x
        title_top, detail_top = theme.pill_text_tops(
            self.fonts.pill_title.metrics("linespace"), self.scale
        )
        fitted_subject = theme.fit_text(self.fonts.pill_title, event.subject, room)
        self.canvas.create_text(
            text_x,
            y + title_top,
            text=fitted_subject,
            anchor="nw",
            font=self.fonts.pill_title,
            fill=title_colour,
        )
        full_detail = line_two(event, day, self._moment)
        detail_cut = self._draw_detail(
            full_detail, text_x, y + detail_top, room, detail_colour, background
        )
        if fitted_subject != event.subject or detail_cut:
            self._truncated[id(event)] = (event.subject, full_detail, event.colour, y)
        self.add_hit(left, y, left + width, y + height, "event", event)

    def _draw_detail(self, text, x, y, width, colour, background):
        """Line 2 in crisp 12 px type. Ongoing events get a live red dot and semibold 'Now'.

        Returns True when the text was truncated with an ellipsis.
        """
        font = self.fonts.time
        if text == "Now" or text.startswith("Now · "):
            halo = self.s(11)
            dot = self.s(6)
            line_h = font.metrics("linespace")
            cx = x + halo / 2
            cy = y + line_h / 2
            halo_colour = theme.mix(theme.RED, background, 0.28)
            self._circle(halo, halo_colour, background, cx, cy)
            self._circle(dot, theme.RED, halo_colour, cx, cy)
            nx = x + halo + self.s(4)
            self.canvas.create_text(nx, y, text="Now", anchor="nw", font=self.fonts.strong, fill=theme.RED)
            rest = text[3:]
            if rest:
                used = (nx - x) + self.fonts.strong.measure("Now")
                fitted = theme.fit_text(font, rest, max(0, width - used))
                self.canvas.create_text(
                    x + used,
                    y,
                    text=fitted,
                    anchor="nw",
                    font=font,
                    fill=colour,
                )
                return fitted != rest
            return False
        fitted = theme.fit_text(font, text, width)
        self.canvas.create_text(
            x, y, text=fitted, anchor="nw", font=font, fill=colour
        )
        return fitted != text

    def _draw_more(self, row, y):
        """Up to three tiny calendar bars, then 'N more events this week'."""
        _kind, count, day, colours = row
        height = self.s(22)
        mid = y + height / 2
        x = self.s(16) + self.s(6)
        bar_h = self.s(12)
        for colour in colours:
            self.canvas.create_rectangle(
                x, mid - bar_h / 2, x + self.s(3), mid + bar_h / 2, fill=colour, outline="", width=0
            )
            x += self.s(3) + self.s(2)
        if colours:
            x += self.s(4)
        this_week = self._layout == "upnext" or self._selected == date.today()
        hot = self._hot == "more"
        self.canvas.create_text(
            x,
            mid,
            text=more_text(count, this_week),
            anchor="w",
            font=self.fonts.event,
            fill=theme.TEXT if hot else theme.SECONDARY,
        )
        self.add_hit(self.s(16), y, self.s(16) + self.s(288), y + height, "more", day)

    def _visible_events(self):
        return [event for event in self._events if event.calendar_id not in self._hidden]

    def _rebuild_menu(self):
        menu = tk.Menu(self, tearoff=0)
        self.add_refresh_and_pin(menu)
        menu.add_command(label="Switch layout", command=self._on_switch)
        self._week_var = tk.BooleanVar(master=self, value=self._week_numbers)
        menu.add_checkbutton(
            label="Show week numbers",
            variable=self._week_var,
            command=self._toggle_weeks,
        )
        self._add_calendar_menu(menu)
        label, item_state = menu_label(self._google_state)
        if label:
            menu.add_command(label=label, command=self._on_google_menu, state=item_state)
        if self._on_hide is not None:
            menu.add_command(label="Hide this card", command=self._on_hide)
        self.add_startup_and_account(menu)
        self.set_menu(menu)
        self._menu_sig = (
            self._signed_in,
            self._account_name,
            self._google_state,
            tuple(self._calendars),
            frozenset(self._hidden),
            self._can_stack,
        )

    def _add_calendar_menu(self, menu):
        microsoft = [item for item in self._calendars if not is_google(item.id)]
        google = [item for item in self._calendars if is_google(item.id)]
        if not microsoft and not google:
            return
        picks = tk.Menu(menu, tearoff=0)
        background = _menu_colour(picks)
        self._checks = {}
        images = []
        if microsoft:
            picks.add_command(label="Microsoft account", state="disabled")
            self._add_calendar_items(picks, microsoft, images, background)
        if google:
            picks.add_command(label="Google account", state="disabled")
            self._add_calendar_items(picks, google, images, background)
        self._menu_images = images
        picks.images = images
        menu.add_cascade(label="Calendars", menu=picks)

    def _add_calendar_items(self, picks, calendars, images, background):
        dot = self.s(8)
        for calendar in calendars:
            var = tk.BooleanVar(master=self, value=calendar.id not in self._hidden)
            self._checks[calendar.id] = var
            image = sprites.circle(dot, calendar.colour, background)
            images.append(image)
            picks.add_checkbutton(
                label=calendar.name,
                image=image,
                compound="left",
                variable=var,
                command=lambda cid=calendar.id, box=var: self._on_toggle(cid, bool(box.get())),
            )

    def _on_google_menu(self):
        if self._on_google is None:
            return
        self._on_google()  # while connecting, the app treats this as "cancel"

    def _toggle_weeks(self):
        self._week_numbers = bool(self._week_var.get())
        if self.mode == "data" and self._layout == "month":
            self.redraw()


def _menu_colour(menu):
    """Blend calendar dots onto the native menu, not the card."""
    try:
        red, green, blue = menu.winfo_rgb(str(menu.cget("background")))
    except tk.TclError:
        red, green, blue = menu.winfo_rgb("SystemMenu")
    return f"#{red // 256:02x}{green // 256:02x}{blue // 256:02x}"

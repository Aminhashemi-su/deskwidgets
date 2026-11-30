"""Borderless card. One white canvas, a hover pin, and drag on the title row."""

import tkinter as tk

from deskwidgets import sprites, theme, winapi


class Card(tk.Toplevel):
    def __init__(
        self,
        root,
        size,
        origin,
        on_exit,
        scale,
        layer=0,
        title="DeskWidgets",
        shown=True,
        glass=False,
        fonts=None,
    ):
        super().__init__(root)
        self._tip_win = None
        self._tip_outer = None
        self._tip_inner = None
        self._tip_bar = None
        self._tip_title = None
        self._tip_sub = None
        self._tip_timer = None
        self._restack_timer = None
        self._item_dragging = False
        self.withdraw()
        self.title(title)
        _apply_icon(self)
        self.scale = scale
        self.width, self.height = size
        self.fonts = fonts if fonts is not None else theme.Fonts(root, scale)
        self.pinned = False
        self.mode = "out"
        self.on_moved = None
        self.on_height = None
        self._hwnd = 0
        self._on_exit = on_exit
        self._on_refresh = None
        self._on_sign_out = None
        self._on_startup = None
        self._on_glass = None
        self._on_stack = None
        self._can_stack = False
        self.glass = bool(glass)
        self._signed_in = False
        self._account_name = ""
        self._accounts = ()  # ((account_id, name), ...) for the menu; names never stored
        self._active_account = None
        self._on_add_account = None
        self._on_switch_account = None
        self._account_var = None
        self._hits = []
        self._images = []
        self._hot = None
        self._hot_payload = None
        self._hot_key = (None, None)
        self._over = False
        self._pressing = False
        self._moved = False
        self._action = None
        self._payload = None
        self._origin = (0, 0)
        self._anchor = (0, 0)
        self._cursor = ""
        x, y = origin
        self.overrideredirect(True)
        self.resizable(False, False)
        self.configure(bg=theme.CARD)
        self.geometry(f"{self.width}x{self.height}+{x}+{y}")
        self.canvas = tk.Canvas(
            self,
            width=self.width,
            height=self.height,
            bg=theme.CARD,
            highlightthickness=0,
            bd=0,
        )
        self.canvas.pack()
        self._menu = tk.Menu(self, tearoff=0)
        self._menu.add_command(label="Exit", command=on_exit)
        self.canvas.bind("<Enter>", self._enter)
        self.canvas.bind("<Leave>", self._leave)
        self.canvas.bind("<Motion>", self._motion)
        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._motion)
        self.canvas.bind("<ButtonRelease-1>", self._release)
        self.canvas.bind("<Button-3>", self._popup)
        self.update_idletasks()
        self._hwnd = int(self.wm_frame(), 16)
        winapi.prepare_card(self._hwnd, layer, theme.current() == "dark")
        if self.glass:
            winapi.set_card_alpha(self._hwnd, theme.GLASS_ALPHA, theme.current() == "dark")
        if winapi.SHADOW == "border":
            self.configure(highlightthickness=1, highlightbackground=theme.HAIRLINE)
        if shown:
            self.deiconify()

    def s(self, value):
        return theme.px(value, self.scale)

    @property
    def hwnd(self):
        return self._hwnd

    def set_menu(self, menu):
        old = getattr(self, "_menu", None)
        self._menu = menu
        if old is not None and old is not menu:
            _destroy_widget(old)

    def set_actions(self, on_refresh, on_sign_out, on_startup, on_glass=None, on_stack=None):
        self._on_refresh = on_refresh
        self._on_sign_out = on_sign_out
        self._on_startup = on_startup
        self._on_glass = on_glass
        self._on_stack = on_stack

    def set_account_actions(self, on_add, on_switch):
        self._on_add_account = on_add
        self._on_switch_account = on_switch

    def set_accounts(self, accounts, active_id):
        """accounts: ((account_id, name or None), ...) with names already cleaned by Auth."""
        cleaned = tuple((account_id, name or "") for account_id, name in accounts)
        if cleaned == self._accounts and active_id == self._active_account:
            return
        self._accounts = cleaned
        self._active_account = active_id
        self.refresh_menu()

    def set_can_stack(self, can_stack):
        want = bool(can_stack)
        if want == self._can_stack:
            return
        self._can_stack = want
        self.refresh_menu()

    def set_glass(self, on):
        """Whole-card opacity ("Glass"), applied via Win32 to keep WS_EX_TOOLWINDOW."""
        self.glass = bool(on)
        winapi.set_card_alpha(
            self._hwnd, theme.GLASS_ALPHA if self.glass else 1.0, theme.current() == "dark"
        )

    def set_session(self, signed_in, name):
        self._signed_in = bool(signed_in)
        if isinstance(name, str):
            name = " ".join(name.split())
        else:
            name = ""
        self._account_name = name[:80] if name else ""

    def add_refresh_and_pin(self, menu):
        state = "normal" if self._signed_in else "disabled"
        menu.add_command(label="Refresh now", command=self._refresh_now, state=state)
        self._pin_var = tk.BooleanVar(master=self, value=self.pinned)
        menu.add_checkbutton(
            label="Pin on top", variable=self._pin_var, command=self._pin_from_menu
        )
        if self._on_glass is not None:
            self._glass_var = tk.BooleanVar(master=self, value=self.glass)
            menu.add_checkbutton(
                label="Glass", variable=self._glass_var, command=self._glass_from_menu
            )
        if self._on_stack is not None and self._can_stack:
            menu.add_command(label="Stack cards", command=self._stack_from_menu)

    def add_startup_and_account(self, menu):
        self._run_var = tk.BooleanVar(master=self, value=winapi.starts_with_windows())
        menu.add_checkbutton(
            label="Start with Windows",
            variable=self._run_var,
            command=self._startup_from_menu,
        )
        menu.add_separator()
        if self._signed_in:
            self._add_account_items(menu)
            menu.add_command(label="Sign out", command=self._sign_out_now)
        else:
            menu.add_command(label="Sign out", state="disabled")
        menu.add_command(label="Exit", command=self._on_exit)

    def _add_account_items(self, menu):
        """One account: "Signed in as ...". Several: a radio item per account to switch."""
        accounts = self._accounts
        if len(accounts) > 1 and self._on_switch_account is not None:
            self._account_var = tk.StringVar(master=self, value=self._active_account or "")
            for number, (account_id, name) in enumerate(accounts, 1):
                if account_id == self._active_account and self._account_name:
                    name = self._account_name
                menu.add_radiobutton(
                    label=name or "Account {0}".format(number),
                    value=account_id,
                    variable=self._account_var,
                    command=lambda chosen=account_id: self._switch_account_now(chosen),
                )
        else:
            self._account_var = None
            label = "Signed in as " + self._account_name if self._account_name else "Signed in"
            menu.add_command(label=label, state="disabled")
        if self._on_add_account is not None:
            menu.add_command(label="Add account…", command=self._add_account_now)

    def _switch_account_now(self, account_id):
        # The app decides: during a switch, picking the shown account again cancels it.
        if self._on_switch_account is not None:
            self._on_switch_account(account_id)

    def _add_account_now(self):
        if self._on_add_account is not None:
            self._on_add_account()

    def _refresh_now(self):
        if self._signed_in and self._on_refresh is not None:
            self._on_refresh()

    def _pin_from_menu(self):
        want = bool(self._pin_var.get())
        if want == self.pinned:
            return
        self.pinned = want
        winapi.set_pinned(self._hwnd, self.pinned)
        self.draw_pin()

    def _glass_from_menu(self):
        if self._on_glass is not None:
            self._on_glass(bool(self._glass_var.get()))

    def _stack_from_menu(self):
        if self._on_stack is not None:
            self._on_stack()

    def _startup_from_menu(self):
        if self._on_startup is not None:
            self._on_startup(bool(self._run_var.get()))

    def _sign_out_now(self):
        if self._on_sign_out is not None:
            self._on_sign_out()


    def origin(self):
        """Real window position, also right while the card is withdrawn (winfo_x/y are not)."""
        pos = winapi.window_origin(self._hwnd)
        if pos is None:
            return self.winfo_x(), self.winfo_y()
        return pos

    def show_on_screen(self, origin, size):
        width = size[0]
        x, y = self.origin()
        if not winapi.on_screen(x, y, width):
            # Remembered origins follow the card, so they can be off-screen too (monitor
            # unplugged). Fall back to the work area's top-right corner, which always is.
            if winapi.on_screen(origin[0], origin[1], width):
                target = origin
            else:
                left, top, right, _bottom = winapi.work_area()
                margin = self.s(theme.MARGIN)
                target = (max(left, right - margin - width), top + margin)
            self.move_to(*target)
        winapi.refresh_card_style(self._hwnd, theme.current() == "dark")
        self.deiconify()
        if self.glass:
            winapi.set_card_alpha(self._hwnd, theme.GLASS_ALPHA, theme.current() == "dark")
        if self.pinned:
            winapi.set_pinned(self._hwnd, True)
        else:
            winapi.restack_desktop()

    def content_height(self):
        """Physical height for the current data, or None while a load is in progress."""
        return None

    def refresh_menu(self):
        pass

    def apply_theme(self):
        self.hide_tooltip()
        self.configure(bg=theme.CARD)
        self.canvas.configure(bg=theme.CARD)
        winapi.refresh_card_style(self._hwnd, theme.current() == "dark")
        if winapi.SHADOW == "border":
            self.configure(highlightbackground=theme.HAIRLINE)
        self.redraw()

    def withdraw(self):
        self.hide_tooltip()
        if getattr(self, "_item_dragging", False):
            self._item_dragging = False
            self._pressing = False
            self.on_item_drag_cancel()
        super().withdraw()

    def destroy(self):
        self.hide_tooltip()
        if getattr(self, "_restack_timer", None) is not None:
            try:
                self.after_cancel(self._restack_timer)
            except tk.TclError:
                pass
            self._restack_timer = None
        if getattr(self, "_menu", None) is not None:
            _destroy_widget(self._menu)
            self._menu = None
        if self._tip_win is not None:
            _destroy_widget(self._tip_win)
            self._tip_win = None
            self._tip_outer = None
            self._tip_inner = None
            self._tip_bar = None
            self._tip_title = None
            self._tip_sub = None
        super().destroy()

    def tooltip_for(self, action, payload):
        """Return (title, subtitle, accent, row_top) for a truncated hovered item, or None."""
        return None

    def bind_scroll(self, widgets, on_step):
        """Call on_step(-1) / on_step(1) for each scroll notch up / down over these widgets.

        A mouse wheel sends <MouseWheel> in notches of 120. Tk 9 sends touchpad
        swipes as <TouchpadScroll> instead, in small packed deltas, so those are
        added up until they make a whole notch.
        """
        acc = [0]

        def notch(delta):
            if (delta > 0) != (acc[0] > 0):
                acc[0] = 0  # A swipe the other way starts fresh, so reversing reacts at once.
            acc[0] += delta
            if abs(acc[0]) < 120:
                return
            steps = int(acc[0] / 120)
            acc[0] -= steps * 120
            # Positive delta is "up", like the wheel.
            on_step(-1 if steps > 0 else 1)

        def wheel(event):
            acc[0] = 0
            if event.delta:
                on_step(-1 if event.delta > 0 else 1)
            return "break"

        def touchpad(event):
            # %D packs the x delta in the high 16 bits and y in the low 16, both signed.
            dy = event.delta & 0xFFFF
            if dy >= 0x8000:
                dy -= 0x10000
            if dy:
                notch(dy)
            return "break"

        for widget in widgets:
            widget.bind("<MouseWheel>", wheel)
            try:
                widget.bind("<TouchpadScroll>", touchpad)
            except tk.TclError:
                pass  # Tk 8.6 has no touchpad event; there the touchpad sends <MouseWheel>.

    def hide_tooltip(self):
        if self._tip_timer is not None:
            try:
                self.after_cancel(self._tip_timer)
            except tk.TclError:
                pass
            self._tip_timer = None
        if self._tip_win is not None:
            try:
                self._tip_win.withdraw()
            except tk.TclError:
                pass

    def _schedule_tooltip(self, action, payload):
        self.hide_tooltip()
        info = self.tooltip_for(action, payload)
        if not info:
            return
        if len(info) == 2:
            title, row_top = info
            subtitle, accent = "", theme.BLUE
        else:
            title, subtitle, accent, row_top = info
        if not title:
            return
        self._tip_timer = self.after(
            260, lambda t=title, s=subtitle, a=accent, y=row_top: self._show_tooltip(t, y, s, a)
        )

    def _show_tooltip(self, text, row_top, subtitle="", accent=None):
        self._tip_timer = None
        if not self._over or self._pressing:
            return
        dark = theme.current() == "dark"
        bg = "#28282B" if dark else "#FFFFFF"
        border = "#45454A" if dark else "#D1D1D6"
        fg = theme.TEXT
        sub_fg = theme.SECONDARY
        bar_colour = accent or theme.BLUE
        if self._tip_win is None:
            tip = tk.Toplevel(self)
            tip.withdraw()
            tip.overrideredirect(True)
            tip.resizable(False, False)
            outer = tk.Frame(tip, bg=border, bd=0, highlightthickness=0)
            outer.pack(fill="both", expand=True)
            inner = tk.Frame(outer, bg=bg, bd=0, highlightthickness=0)
            inner.pack(fill="both", expand=True, padx=1, pady=1)
            bar = tk.Frame(inner, bg=bar_colour, width=self.s(3), bd=0, highlightthickness=0)
            bar.pack(side="left", fill="y", padx=(self.s(10), self.s(8)), pady=self.s(8))
            text_box = tk.Frame(inner, bg=bg, bd=0, highlightthickness=0)
            text_box.pack(side="left", fill="both", expand=True, padx=(0, self.s(12)), pady=self.s(7))
            title_lbl = tk.Label(
                text_box,
                bg=bg,
                fg=fg,
                font=self.fonts.pill,
                justify="left",
                anchor="w",
                wraplength=self.s(246),
            )
            title_lbl.pack(anchor="w")
            sub_lbl = tk.Label(
                text_box,
                bg=bg,
                fg=sub_fg,
                font=self.fonts.time,
                justify="left",
                anchor="w",
                wraplength=self.s(246),
            )
            self._tip_win = tip
            self._tip_outer = outer
            self._tip_inner = inner
            self._tip_bar = bar
            self._tip_text_box = text_box
            self._tip_title = title_lbl
            self._tip_sub = sub_lbl
        self._tip_win.configure(bg=border)
        self._tip_outer.configure(bg=border)
        self._tip_inner.configure(bg=bg)
        self._tip_text_box.configure(bg=bg)
        self._tip_bar.configure(bg=bar_colour)
        self._tip_title.configure(text=text, bg=bg, fg=fg, wraplength=self.s(246))
        if subtitle:
            self._tip_sub.configure(text=subtitle, bg=bg, fg=sub_fg, wraplength=self.s(246))
            if not self._tip_sub.winfo_manager():
                self._tip_sub.pack(anchor="w", pady=(self.s(2), 0))
        elif self._tip_sub.winfo_manager():
            self._tip_sub.pack_forget()
        self._tip_win.update_idletasks()
        tip_w = self._tip_win.winfo_reqwidth()
        tip_h = self._tip_win.winfo_reqheight()
        left, top_area, right_area, bottom_area = winapi.work_area()
        x = self.winfo_rootx() + self.s(16)
        if right_area > left:
            x = max(left + self.s(8), min(x, right_area - tip_w - self.s(8)))
        # Avoid covering the card's header when hovering the very first row.
        below_y = self.winfo_rooty() + int(row_top) + self.s(theme.PILL_HEIGHT) + self.s(6)
        above_y = self.winfo_rooty() + int(row_top) - tip_h - self.s(6)
        prefer_below = int(row_top) < self.s(80)
        if prefer_below and (bottom_area <= top_area or below_y + tip_h <= bottom_area - self.s(4)):
            y = below_y
        elif above_y >= top_area + self.s(4):
            y = above_y
        else:
            y = below_y
        if bottom_area > top_area:
            y = max(top_area + self.s(4), min(y, bottom_area - tip_h - self.s(4)))
        self._tip_win.geometry(f"{tip_w}x{tip_h}+{int(x)}+{int(y)}")
        self._tip_win.deiconify()
        try:
            hwnd = int(self._tip_win.wm_frame(), 16)
            winapi.prepare_tooltip(hwnd, dark)
        except (tk.TclError, ValueError):
            pass

    def redraw(self):
        height = self.content_height()
        if height is not None:
            self._resize(height)
        self._hits = []
        self._images = []
        self.canvas.delete("all")
        self.draw()
        self.draw_pin()
        self.style_hot()

    def _resize(self, height):
        height = int(height)
        if height < 1 or height == self.height:
            return
        x, y = self.origin()
        self.height = height
        self.geometry(f"{self.width}x{self.height}+{x}+{y}")
        self.canvas.configure(width=self.width, height=self.height)
        if self.on_height is not None:
            self.on_height()

    def draw(self):
        pass

    def activate(self, action, payload):
        pass

    def style_hot(self):
        pass

    def open_context(self, action, payload, event):
        return False

    def add_hit(self, x1, y1, x2, y2, action, payload=None):
        self._hits.append((x1, y1, x2, y2, action, payload))

    def sprite(self, image):
        self._images.append(image)
        return image

    def draw_rounded_rect(self, x, y, width, height, radius, fill, bg):
        sprites.draw_rounded_rect(
            self.canvas, x, y, width, height, radius, fill, bg, keep=self._images
        )

    def hit_test(self, x, y):
        for x1, y1, x2, y2, action, payload in reversed(self._hits):
            if x1 <= x < x2 and y1 <= y < y2:
                return action, payload
        if y < self.s(16 + 22) or self.mode != "data":
            return "drag", None
        return None, None

    def toggle_pin(self):
        self.pinned = not self.pinned
        winapi.set_pinned(self._hwnd, self.pinned)
        self.draw_pin()

    def draw_icon_backdrop(self, item_id, x, y, tag="icon_hot"):
        """Soft 22 px circular hover backdrop placed cleanly behind a header icon."""
        if item_id is None:
            return
        image = self.sprite(sprites.circle(self.s(22), theme.HOVER, theme.CARD))
        bg_id = self.canvas.create_image(x, y, image=image, tags=tag)
        self.canvas.tag_lower(bg_id, item_id)

    def draw_pin(self):
        self.canvas.delete("pin")
        self._hits = [hit for hit in self._hits if hit[4] not in ("pin", "menu")]
        menu_x, pin_x, mid, size = self.chrome_centers()
        half = size / 2 + self.s(4)
        if self._over:
            if self._hot == "menu":
                image = self.sprite(sprites.circle(self.s(22), theme.HOVER, theme.CARD))
                self.canvas.create_image(menu_x, mid, image=image, tags="pin")
            colour = theme.TEXT if self._hot == "menu" else theme.MUTED
            self.canvas.create_text(
                menu_x, mid, text=theme.MORE, font=self.fonts.icon13, fill=colour, tags="pin"
            )
            self.add_hit(menu_x - half, mid - half, menu_x + half, mid + half, "menu")
        if not (self.pinned or self._over):
            return
        if self._hot == "pin":
            image = self.sprite(sprites.circle(self.s(22), theme.HOVER, theme.CARD))
            self.canvas.create_image(pin_x, mid, image=image, tags="pin")
        glyph = theme.PINNED if self.pinned else theme.PIN
        colour = theme.TEXT if self.pinned or self._hot == "pin" else theme.MUTED
        self.canvas.create_text(
            pin_x, mid, text=glyph, font=self.fonts.icon13, fill=colour, tags="pin"
        )
        self.add_hit(pin_x - half, mid - half, pin_x + half, mid + half, "pin")

    def draw_signed_out(self, icon, message, signing):
        icon_box = self.s(28)
        message_h = self.fonts.event.metrics("linespace")
        pill_w = self.s(120)
        pill_h = self.s(32)
        block = icon_box + self.s(10) + message_h + self.s(14) + pill_h
        top = (self.height - block) / 2
        cx = self.width / 2
        self.canvas.create_text(
            cx,
            top + icon_box / 2,
            text=icon,
            font=self.fonts.icon28,
            fill=theme.MUTED,
        )
        message_top = top + icon_box + self.s(10)
        self.canvas.create_text(
            cx,
            message_top,
            text=message,
            anchor="n",
            font=self.fonts.event,
            fill=theme.SECONDARY,
        )
        pill_top = message_top + message_h + self.s(14)
        self.draw_rounded_rect(
            cx - pill_w / 2, pill_top, pill_w, pill_h, self.s(16), theme.TEXT, theme.CARD
        )
        label = "Signing in\u2026" if signing else "Sign in"
        self.canvas.create_text(
            cx,
            pill_top + pill_h / 2,
            text=label,
            font=self.fonts.pill,
            fill=theme.CARD,
        )
        if not signing:
            self.add_hit(cx - pill_w / 2, pill_top, cx + pill_w / 2, pill_top + pill_h, "signin")

    def draw_error(self, message):
        line = self.fonts.event.metrics("linespace")
        gap = self.s(8)
        block = line + gap + line
        top = (self.height - block) / 2
        cx = self.width / 2
        self.canvas.create_text(
            cx, top, text=message, anchor="n", font=self.fonts.event, fill=theme.SECONDARY
        )
        retry_top = top + line + gap
        self.canvas.create_text(
            cx, retry_top, text="Try again", anchor="n", font=self.fonts.event, fill=theme.BLUE
        )
        width = self.fonts.event.measure("Try again") + self.s(8)
        self.add_hit(cx - width / 2, retry_top, cx + width / 2, retry_top + line, "retry")

    def chrome_centers(self):
        """Centres of the "…" button and the pin. The slots stay reserved while they are hidden."""
        pad = self.s(16)
        size = self.s(13)
        mid_y = pad + self.s(22) / 2
        pin_x = self.width - pad - size / 2
        menu_x = pin_x - self.s(8) - size
        return menu_x, pin_x, mid_y, size

    def nudge(self, dx, dy):
        if dx or dy:
            x, y = self.origin()
            self.move_to(x + int(dx), y + int(dy))

    def move_to(self, x, y):
        # Tk applies geometry changes at idle time. A z-order SetWindowPos (restack_desktop,
        # lift_cards) before then makes Windows report the old position back to Tk, which
        # drops the pending move, so the stacked To Do card stayed under the grown calendar.
        self.geometry(f"+{int(x)}+{int(y)}")
        self.update_idletasks()

    def _enter(self, _event):
        self._over = True
        self.draw_pin()

    def _leave(self, _event):
        self._over = False
        self.hide_tooltip()
        was = self.hover_detail(self._hot)
        self._hot = None
        self._hot_payload = None
        self._hot_key = (None, None)
        if self._pressing:
            return
        self._set_cursor("")
        if was:
            self.redraw()
        else:
            self.draw_pin()
            self.style_hot()

    def _motion(self, event):
        if self._pressing:
            self._drag_to(event)
            return
        action, payload = self.hit_test(event.x, event.y)
        self._set_cursor("hand2" if theme.hand_cursor(action) else "")
        key = self.hover_key(action, payload)
        if key == self._hot_key:
            return
        was = self.hover_detail(self._hot)
        self._hot = action
        self._hot_payload = payload
        self._hot_key = key
        if was or self.hover_detail(action):
            self.redraw()
        else:
            self.draw_pin()
            self.style_hot()
        self._schedule_tooltip(action, payload)

    def hover_detail(self, action):
        return action in ("event", "more")

    def hover_key(self, action, payload):
        if self.hover_detail(action):
            return ("detail", id(payload))
        return (action, None)

    def before_press(self, action, payload):
        return False

    def can_drag_item(self, action, payload):
        return False

    def on_item_drag(self, event, action, payload):
        pass

    def on_item_drop(self, event, action, payload):
        pass

    def on_item_drag_cancel(self):
        pass

    def _schedule_restack(self):
        if self._restack_timer is not None:
            try:
                self.after_cancel(self._restack_timer)
            except tk.TclError:
                pass
        self._restack_timer = self.after(1, self._run_restack)

    def _run_restack(self):
        self._restack_timer = None
        winapi.restack_desktop()

    def _press(self, event):
        self.hide_tooltip()
        action, payload = self.hit_test(event.x, event.y)
        if self.before_press(action, payload):
            self._pressing = False
            self._item_dragging = False
            return
        self._pressing = True
        self._moved = False
        self._item_dragging = False
        self._action, self._payload = action, payload
        self._origin = (event.x_root, event.y_root)
        self._anchor = (event.x_root - self.winfo_x(), event.y_root - self.winfo_y())
        if not self.pinned:
            self._schedule_restack()

    def _drag_to(self, event):
        threshold = self.s(6)
        if abs(event.x_root - self._origin[0]) >= threshold or abs(event.y_root - self._origin[1]) >= threshold:
            self._moved = True
        if not self._moved:
            return
        if self._action in ("drag", "title"):
            nx = event.x_root - self._anchor[0]
            ny = event.y_root - self._anchor[1]
            ox, oy = self.winfo_x(), self.winfo_y()
            self.geometry(f"+{nx}+{ny}")
            if self.on_moved is not None and (nx != ox or ny != oy):
                self.on_moved(nx - ox, ny - oy, False)
            return
        if self._item_dragging or self.can_drag_item(self._action, self._payload):
            self._item_dragging = True
            self.on_item_drag(event, self._action, self._payload)

    def _release(self, event):
        action, payload, moved = self._action, self._payload, self._moved
        dragging_item = self._item_dragging
        self._pressing = False
        self._item_dragging = False
        if dragging_item:
            self.on_item_drop(event, action, payload)
            return
        if moved and action in ("drag", "title"):
            if self.on_moved is not None:
                self.on_moved(0, 0, True)
            self._schedule_restack()
            return
        if action is None:
            return
        if moved:
            # Small hand drift shouldn't cancel a click if release stays on the same target.
            end_action, end_payload = self.hit_test(event.x, event.y)
            if end_action != action or end_payload != payload:
                return
        if action == "pin":
            self.toggle_pin()
            return
        if action == "menu":
            self.popup_menu()
            return
        self.activate(action, payload)

    def popup_menu(self):
        winapi.forget_startup_state()  # the user may have changed it in Windows Settings
        self.refresh_menu()
        x = self.winfo_rootx() + self.width - self.s(12)
        y = self.winfo_rooty() + self.s(40)
        # Post after the click that opened it, or the release closes the menu at once.
        self.after(10, lambda: _post_menu(self._menu, x, y))

    def _popup(self, event):
        if self._item_dragging:
            self._item_dragging = False
            self._pressing = False
            self.on_item_drag_cancel()
            return
        action, payload = self.hit_test(event.x, event.y)
        if self.open_context(action, payload, event):
            return
        winapi.forget_startup_state()  # the user may have changed it in Windows Settings
        self.refresh_menu()
        self._menu.tk_popup(event.x_root, event.y_root)
        self._menu.grab_release()

    def _set_cursor(self, cursor):
        if cursor != self._cursor:
            self._cursor = cursor
            self.canvas.configure(cursor=cursor)


def _destroy_widget(widget):
    try:
        widget.destroy()
    except tk.TclError:
        return


def _apply_icon(window):
    try:
        window.iconbitmap(winapi.icon_path())
    except tk.TclError:
        return


def _post_menu(menu, x, y):
    try:
        menu.tk_popup(x, y)
        menu.grab_release()
    except tk.TclError:
        return

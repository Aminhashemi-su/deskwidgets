"""state.json: hidden calendar ids, which cards are open, where they sit,
the calendar layout, glass on or off, whether the user signed out, the active
account's broker id (a stable pseudonymous id, like the list ids), and the To Do
list picked for each account.

Names, emails, subjects, titles and tokens are never written. A missing or
corrupt file means the defaults. The write is atomic: a temp file, then replace.
"""

import json
import os

from deskwidgets import config

LAYOUTS = ("upnext", "month")


def path():
    root = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(root, config.APP_NAME, "state.json")


class State:
    def __init__(
        self,
        hidden_calendars=(),
        list_id=None,
        stacked=True,
        calendar=None,
        todo=None,
        show_calendar=True,
        show_todo=True,
        signed_out=False,
        layout="upnext",
        glass=True,
        task_order=None,
        account_id=None,
        account_lists=None,
    ):
        self.hidden_calendars = tuple(hidden_calendars)
        self.list_id = list_id
        self.stacked = bool(stacked)
        self.calendar = calendar
        self.todo = todo
        self.show_calendar = bool(show_calendar)
        self.show_todo = bool(show_todo)
        self.signed_out = bool(signed_out)
        self.layout = layout if layout in LAYOUTS else "upnext"
        self.glass = bool(glass)
        self.task_order = _task_order(task_order)
        self.account_id = _text(account_id)
        self.account_lists = _account_lists(account_lists)


def defaults():
    return State()


def load(file):
    try:
        with open(file, encoding="utf-8") as handle:
            raw = json.load(handle)
    except (OSError, ValueError, UnicodeError):
        return defaults()
    if not isinstance(raw, dict):
        return defaults()
    return State(
        _ids(raw.get("hidden_calendars")),
        _text(raw.get("list_id")),
        raw.get("stacked") if isinstance(raw.get("stacked"), bool) else True,
        _point(raw.get("calendar")),
        _point(raw.get("todo")),
        _flag(raw.get("show_calendar")),
        _flag(raw.get("show_todo")),
        raw.get("signed_out") if isinstance(raw.get("signed_out"), bool) else False,
        raw.get("layout") if raw.get("layout") in LAYOUTS else "upnext",
        _flag(raw.get("glass")),
        _task_order(raw.get("task_order")),
        _text(raw.get("account_id")),
        _account_lists(raw.get("account_lists")),
    )


def save(file, state):
    folder = os.path.dirname(file)
    if folder:
        os.makedirs(folder, exist_ok=True)
    order = _task_order(getattr(state, "task_order", None))
    payload = {
        "hidden_calendars": list(state.hidden_calendars),
        "list_id": state.list_id,
        "stacked": bool(state.stacked),
        "calendar": list(state.calendar) if state.calendar else None,
        "todo": list(state.todo) if state.todo else None,
        "show_calendar": bool(state.show_calendar),
        "show_todo": bool(state.show_todo),
        "signed_out": bool(state.signed_out),
        "layout": state.layout if state.layout in LAYOUTS else "upnext",
        "glass": bool(state.glass),
        "task_order": {lid: list(ids) for lid, ids in order.items()},
        "account_id": _text(getattr(state, "account_id", None)),
        "account_lists": _account_lists(getattr(state, "account_lists", None)),
    }
    temporary = file + ".tmp"
    with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, indent=2)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, file)


def _ids(value):
    if not isinstance(value, list):
        return ()
    found = []
    for item in value:
        if isinstance(item, str) and item and item not in found:
            found.append(item)
    return tuple(found)


def _task_order(value):
    """Map of list_id -> tuple of opaque task IDs. Never stores titles."""
    if not isinstance(value, dict):
        return {}
    cleaned = {}
    for list_id, ids in value.items():
        if not isinstance(list_id, str) or not list_id:
            continue
        if isinstance(ids, tuple):
            ids = list(ids)
        kept = _ids(ids)
        if kept:
            cleaned[list_id] = kept
    return cleaned


def _account_lists(value):
    """Map of broker account id -> To Do list id. Never stores names or emails."""
    if not isinstance(value, dict):
        return {}
    return {
        account: list_id
        for account, list_id in value.items()
        if isinstance(account, str) and account and isinstance(list_id, str) and list_id
    }


def _text(value):
    if isinstance(value, str) and value:
        return value
    return None


def _flag(value):
    """Missing or non-boolean means shown. An old state file has neither key."""
    if isinstance(value, bool):
        return value
    return True


def _point(value):
    if not isinstance(value, list) or len(value) != 2:
        return None
    x, y = value
    if isinstance(x, bool) or isinstance(y, bool):
        return None
    if not isinstance(x, (int, float)) or not isinstance(y, (int, float)):
        return None
    return int(x), int(y)

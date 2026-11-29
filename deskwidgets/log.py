"""Rotating error log. Error types, HTTP status codes, and Graph request ids only.

Two files, each capped at 256 KB: log.txt and, after a rotation, log.txt.1.
Names, emails, subjects, titles, tokens, and URLs are not accepted.
"""

import os
import re
import threading
from datetime import datetime

from deskwidgets import config

_LIMIT = 256 * 1024
_KIND = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,40}$")
_REQUEST_ID = re.compile(r"^[0-9a-fA-F-]{8,64}$")
_WHEN = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$")
_lock = threading.Lock()


def path():
    root = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(root, config.APP_NAME, "log.txt")


def safe_kind(kind):
    return isinstance(kind, str) and _KIND.fullmatch(kind) is not None


def safe_request_id(value):
    return isinstance(value, str) and _REQUEST_ID.fullmatch(value) is not None


_PACKAGE = os.path.normcase(os.path.dirname(os.path.abspath(__file__)))
_SKIP = frozenset(("worker", "log"))


def error_kind(exc):
    """Error type plus the innermost line of our own code, e.g. TypeError_auth_72.

    Only a file name and a line number are added. No message text or values.
    """
    name = re.sub(r"[^A-Za-z0-9_]", "", type(exc).__name__) or "error"
    where = None
    tb = exc.__traceback__
    while tb is not None:
        path_ = os.path.normcase(os.path.abspath(tb.tb_frame.f_code.co_filename))
        module = os.path.splitext(os.path.basename(path_))[0]
        if path_.startswith(_PACKAGE + os.sep) and module not in _SKIP:
            where = (re.sub(r"[^A-Za-z0-9_]", "", module), tb.tb_lineno)
        tb = tb.tb_next
    if where is None:
        return name[:41] if name[0].isalpha() else "error"
    suffix = "_{0}_{1}".format(*where)
    kind = name[: max(1, 41 - len(suffix))] + suffix
    return kind if safe_kind(kind) else (name[:41] if safe_kind(name[:41]) else "error")


def record(kind, status=None, request_id=None, now=None, file=None, limit=_LIMIT):
    """Append one line. A bad kind is dropped. A bad request id is omitted."""
    if not safe_kind(kind):
        return
    moment = now if isinstance(now, str) and _WHEN.fullmatch(now) else None
    if moment is None:
        moment = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    status_text = ""
    if isinstance(status, int) and not isinstance(status, bool) and 0 <= status <= 999:
        status_text = " {0}".format(status)
    rid = ""
    if safe_request_id(request_id):
        rid = " " + request_id
    line = "{0} {1}{2}{3}\n".format(moment, kind, status_text, rid)
    target = file or path()
    try:
        with _lock:
            _append(target, line, limit)
    except OSError:
        return


def _append(target, line, limit):
    folder = os.path.dirname(target)
    if folder:
        os.makedirs(folder, exist_ok=True)
    size = os.path.getsize(target) if os.path.exists(target) else 0
    encoded = line.encode("utf-8")
    if size and size + len(encoded) > limit:
        os.replace(target, target + ".1")
    with open(target, "a", encoding="utf-8", newline="\n") as handle:
        handle.write(line)

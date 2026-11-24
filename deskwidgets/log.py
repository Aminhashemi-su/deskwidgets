"""Rotating error log. Error types, HTTP status codes, and Graph request ids only.

Two files, each capped at 256 KB: log.txt and, after a rotation, log.txt.1.
Names, emails, subjects, titles, tokens, and URLs are not accepted.
"""

import os
import re
import threading
from datetime import datetime

_LIMIT = 256 * 1024
_KIND = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,40}$")
_REQUEST_ID = re.compile(r"^[0-9a-fA-F-]{8,64}$")
_WHEN = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$")
_lock = threading.Lock()


def path():
    root = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(root, "DeskWidgets", "log.txt")


def safe_kind(kind):
    return isinstance(kind, str) and _KIND.fullmatch(kind) is not None


def safe_request_id(value):
    return isinstance(value, str) and _REQUEST_ID.fullmatch(value) is not None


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

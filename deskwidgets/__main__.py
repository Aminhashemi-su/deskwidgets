"""python -m deskwidgets (the MSIX entry point). Leaves a trace if startup fails."""

import faulthandler
import os
import threading

from deskwidgets import log

_CRASH_LIMIT = 256 * 1024
_WATCH_SEC = 120


def _crash_file():
    """Native crashes while starting (e.g. a bad ctypes call) go to crash.txt next to log.txt.

    Windows reports some exceptions that ctypes/COM then handle, so this is a diagnostic dump,
    not proof of a crash, and it is only armed for the first two minutes.
    """
    try:
        folder = os.path.dirname(log.path())
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, "crash.txt")
        if os.path.exists(path) and os.path.getsize(path) > _CRASH_LIMIT:
            os.replace(path, path + ".1")
        handle = open(path, "a", encoding="utf-8")
        faulthandler.enable(handle)
        stop = threading.Timer(_WATCH_SEC, faulthandler.disable)
        stop.daemon = True
        stop.start()
        return handle
    except OSError:
        return None


_crash = _crash_file()
try:
    from deskwidgets.app import main

    main()
except Exception as exc:
    log.record(log.error_kind(exc))
    raise

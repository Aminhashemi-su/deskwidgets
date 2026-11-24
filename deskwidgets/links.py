"""Open the Outlook calendar and Microsoft To Do. URLs are never logged: a web link identifies the event."""

import os
from urllib.parse import urlparse

from deskwidgets import log

CALENDAR_APP = "ms-outlook://calendar"
WEB_CALENDAR = "https://outlook.live.com/calendar/0/view/month"
# Registered by the Microsoft.Todos package (AppxManifest: ms-todo and ms-to-do).
TODO_APP = "ms-todo:"
WEB_TODO = "https://to-do.live.com/tasks/"
_HOSTS = frozenset(("outlook.live.com", "outlook.office.com", "outlook.office365.com"))
_GOOGLE_HOSTS = frozenset(("www.google.com", "calendar.google.com"))


def outlook_event_url(url):
    """The URL when it is https on an Outlook host. Anything else is refused."""
    return _https_host(url, _HOSTS)


def web_event_url(url):
    """https on an Outlook host, or on www.google.com / calendar.google.com."""
    return _https_host(url, _HOSTS | _GOOGLE_HOSTS)


def _https_host(url, hosts):
    if not isinstance(url, str) or not url:
        return None
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.username or parsed.password:
        return None
    if parsed.scheme == "https" and host in hosts:
        return url
    return None


def open_in_app(link=None, start=None):
    """Left-click: the Outlook app, then the event's web link if the app is missing.

    `link` is None for "+N more", which falls back to the calendar on the web.
    """
    start = start or os.startfile
    try:
        start(CALENDAR_APP)
    except OSError:
        _open_web(link, start, generic=link is None)


def open_todo_app(start=None):
    """The Microsoft To Do app, or To Do on the web when the app is missing."""
    start = start or os.startfile
    try:
        start(TODO_APP)
    except OSError:
        try:
            start(WEB_TODO)
        except OSError:
            pass


def open_in_browser(link, start=None):
    """Right-click: that event's web page, and only on an allowed host."""
    _open_web(link, start or os.startfile, generic=False)


def _open_web(link, start, generic):
    safe = web_event_url(link)
    if link and safe is None:
        log.record("badlink")
    if safe is None and generic:
        safe = WEB_CALENDAR
    if safe is None:
        return
    try:
        start(safe)
    except OSError:
        pass

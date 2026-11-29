"""Graph calendar calls. Event text stays in memory for the card and is not logged."""

import time
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote, urlparse

from deskwidgets import log, winhttp
from deskwidgets.model import CalendarInfo, Event, Task, TaskList, colour_for, order_tasks, utc_stamp

_GRAPH = "graph.microsoft.com"
_RETRY = frozenset((429, 503, 504))
_RETRY_CAP = 300
_INLINE_RETRY_MAX = 5
_CALENDAR_LIST_TTL = 3600.0
_TODO_LIST_TTL = 3600.0
# location is the place name only. The card keeps displayName and nothing else.
_EVENT_SELECT = "subject,start,end,isAllDay,webLink,location"


class Graph:
    def __init__(self):
        self._session = winhttp.Session()
        self._task_filter = None
        self.retry_after = None
        self._calendars = None
        self._calendars_at = 0.0
        self._todo_lists = None
        self._todo_lists_at = 0.0

    def clear_cache(self):
        """Drop cached calendar and To Do lists (on sign-out or explicit refresh)."""
        self._calendars = None
        self._calendars_at = 0.0
        self._todo_lists = None
        self._todo_lists_at = 0.0

    def clear_task_lists(self):
        """Drop cached To Do lists (on explicit task refresh or list deletion)."""
        self._todo_lists = None
        self._todo_lists_at = 0.0

    @property
    def session(self):
        """The shared session. Google calls use it too, one request at a time."""
        return self._session

    def load(self, token, hidden, start_naive, end_naive, force_list=False):
        """Return (CalendarLoad or None, HTTP status).

        Status is 200 when the calendar list loaded. A single calendar that
        fails is skipped; its status is kept on the result and the others show.
        The calendar list itself is cached in memory for one hour.
        """
        now = time.monotonic()
        if (
            not force_list
            and self._calendars is not None
            and (now - self._calendars_at) < _CALENDAR_LIST_TTL
        ):
            calendars = list(self._calendars)
        else:
            rows, status = self._values(
                token,
                "https://graph.microsoft.com/v1.0/me/calendars",
                {"$select": "id,name,hexColor,isDefaultCalendar"},
            )
            if rows is None:
                return None, status
            calendars = []
            for index, row in enumerate(rows):
                calendar = _calendar(row, index)
                if calendar is not None:
                    calendars.append(calendar)
            self._calendars = tuple(calendars)
            self._calendars_at = now
        start = utc_stamp(start_naive)
        end = utc_stamp(end_naive)
        events = []
        failed = []
        hidden = set(hidden)
        for calendar in calendars:
            if calendar.id in hidden:
                continue
            view, view_status = self._values(
                token,
                "https://graph.microsoft.com/v1.0/me/calendars/{0}/calendarView".format(
                    quote(calendar.id, safe="")
                ),
                event_query(start, end),
            )
            if view is None:
                failed.append(view_status)
                continue
            for row in view:
                event = parse_event(row, calendar)
                if event is not None:
                    events.append(event)
        events.sort(key=lambda event: event.sort_key())
        return CalendarLoad(calendars, events, tuple(failed)), 200

    def _values(self, token, url, params):
        response = self._get(url, token, params)
        if response is None:
            return None, 0
        if response.status_code != 200:
            return None, response.status_code
        rows = []
        seen = set()
        while True:
            try:
                payload = response.json()
            except ValueError:
                return None, response.status_code
            value = payload.get("value") if isinstance(payload, dict) else None
            if isinstance(value, list):
                rows.extend(item for item in value if isinstance(item, dict))
            link = next_link(payload)
            if not link or link in seen:
                return rows, 200
            seen.add(link)
            response = self._get(link, token, None)
            if response is None:
                return None, 0
            if response.status_code != 200:
                return None, response.status_code

    def _get(self, url, token, params):
        if not _allowed(url):
            return None
        response = self._send("GET", url, token, params, None)
        if response is not None and response.status_code in _RETRY:
            # One short inline retry only: a long Retry-After is left to the scheduler so the
            # single worker thread never blocks task edits for minutes.
            time.sleep(min(self.retry_after or 1, _INLINE_RETRY_MAX))
            response = self._send("GET", url, token, params, None)
        return response

    def _send(self, method, url, token, params, body):
        try:
            kwargs = {
                "headers": {
                    "Authorization": "Bearer " + token,
                    "Accept": "application/json",
                },
                "timeout": (5, 15),
                "allow_redirects": False,
            }
            if params is not None:
                kwargs["params"] = params
            if method != "GET":
                kwargs["json"] = body
            response = self._session.request(method, url, **kwargs)
        except (winhttp.HttpError, OSError) as exc:
            log.record(type(exc).__name__)
            return None
        if response.status_code >= 400:
            log.record("http", response.status_code, _request_id(response))
        if response.status_code in _RETRY:
            self.retry_after = parse_retry_after(response.headers.get("Retry-After"))
        return response

    def load_tasks(self, token, list_id, reuse_list=False):
        now = time.monotonic()
        used_cache = (
            reuse_list
            and self._todo_lists is not None
            and (now - self._todo_lists_at) < _TODO_LIST_TTL
        )
        if used_cache:
            lists = list(self._todo_lists)
        else:
            lists, status = self._fetch_lists(token)
            if lists is None:
                return None, status
        chosen = _choose_list(lists, list_id)
        if chosen is None:
            return TaskLoad(lists, None, ()), 200
        tasks, task_status = self._open_tasks(token, chosen.id)
        if tasks is None and used_cache and task_status in (404, 410):
            # A cached list was deleted remotely; refresh list metadata once and retry.
            self.clear_task_lists()
            lists, status = self._fetch_lists(token)
            if lists is None:
                return None, status
            chosen = _choose_list(lists, list_id)
            if chosen is None:
                return TaskLoad(lists, None, ()), 200
            tasks, task_status = self._open_tasks(token, chosen.id)
        if tasks is None:
            return None, task_status
        return TaskLoad(lists, chosen.id, tuple(tasks)), 200

    def _fetch_lists(self, token):
        # Personal Microsoft accounts reject $select on the lists endpoint (400),
        # even for id and displayName. The full row already has the fields we use.
        rows, status = self._values(
            token,
            "https://graph.microsoft.com/v1.0/me/todo/lists",
            None,
        )
        if rows is None:
            return None, status
        lists = [item for item in (parse_list(row) for row in rows) if item is not None]
        self._todo_lists = tuple(lists)
        self._todo_lists_at = time.monotonic()
        return lists, 200

    def _open_tasks(self, token, list_id):
        url = "https://graph.microsoft.com/v1.0/me/todo/lists/{0}/tasks".format(
            quote(list_id, safe="")
        )
        # $select on this endpoint is rejected (400) for personal Microsoft accounts.
        # The full task row already includes id, title, status, and dueDateTime.
        base = {"$top": "100"}
        if self._task_filter != "client":
            rows, status = self._values(token, url, {**base, "$filter": "status ne 'completed'"})
            if rows is not None:
                self._task_filter = "server"
                return _open(rows), 200
            if status not in (400, 501):
                return None, status
            self._task_filter = "client"
        rows, status = self._values(token, url, base)
        if rows is None:
            return None, status
        return _open(rows), 200

    def create_task(self, token, list_id, title):
        url = "https://graph.microsoft.com/v1.0/me/todo/lists/{0}/tasks".format(
            quote(list_id, safe="")
        )
        response = self._write("POST", url, token, {"title": title})
        if response is None or response.status_code not in (200, 201):
            return response.status_code if response is not None else 0, None
        try:
            payload = response.json()
        except ValueError:
            return response.status_code, None
        return response.status_code, parse_task(payload)

    def update_task(self, token, list_id, task_id, fields):
        url = "https://graph.microsoft.com/v1.0/me/todo/lists/{0}/tasks/{1}".format(
            quote(list_id, safe=""), quote(task_id, safe="")
        )
        response = self._write("PATCH", url, token, fields)
        if response is None:
            return 0
        return response.status_code

    def remove_task(self, token, list_id, task_id):
        url = "https://graph.microsoft.com/v1.0/me/todo/lists/{0}/tasks/{1}".format(
            quote(list_id, safe=""), quote(task_id, safe="")
        )
        response = self._write("DELETE", url, token, None)
        if response is None:
            return 0
        return response.status_code

    def _write(self, method, url, token, body):
        if not _allowed(url):
            return None
        response = self._send(method, url, token, None, body)
        if method != "POST" and response is not None and response.status_code in _RETRY:
            # One short inline retry only: a long Retry-After is left to the scheduler so the
            # single worker thread never blocks task edits for minutes.
            time.sleep(min(self.retry_after or 1, _INLINE_RETRY_MAX))
            response = self._send(method, url, token, None, body)
        return response


class CalendarLoad:
    def __init__(self, calendars, events, failed):
        self.calendars = calendars
        self.events = events
        self.failed = failed


class TaskLoad:
    def __init__(self, lists, list_id, tasks):
        self.lists = lists
        self.list_id = list_id
        self.tasks = tasks


def event_query(start, end):
    """calendarView query. Location is requested so the card can show its name."""
    return {
        "startDateTime": start,
        "endDateTime": end,
        "$select": _EVENT_SELECT,
        "$orderby": "start/dateTime",
        "$top": "100",
    }


def _request_id(response):
    for key in ("request-id", "client-request-id"):
        value = response.headers.get(key)
        if log.safe_request_id(value):
            return value
    return None


def next_link(payload):
    if not isinstance(payload, dict):
        return None
    link = payload.get("@odata.nextLink")
    if not isinstance(link, str) or not _allowed(link):
        return None
    return link


def parse_retry_after(value, now=None, cap=_RETRY_CAP):
    """Seconds to wait. Missing or unreadable headers wait one second, never past the cap."""
    if value is None:
        return 1
    text = str(value).strip()
    if not text:
        return 1
    if text.isdigit():
        return min(cap, int(text))
    from email.utils import parsedate_to_datetime
    try:
        when = parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError, OverflowError):
        return 1
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    moment = now or datetime.now(timezone.utc)
    seconds = int((when - moment).total_seconds())
    if seconds < 0:
        return 0
    return min(cap, seconds)


def parse_event(row, calendar):
    if not isinstance(row, dict):
        return None
    subject = row.get("subject")
    if not isinstance(subject, str):
        subject = ""
    if row.get("isAllDay") is True:
        start_day = _date_part(row.get("start"))
        end_day = _date_part(row.get("end"))
        if start_day is None or end_day is None or end_day <= start_day:
            return None
        return Event(
            calendar.id,
            calendar.colour,
            subject,
            True,
            None,
            None,
            start_day,
            end_day - timedelta(days=1),
            _event_link(row),
            _location_name(row),
        )
    start = _utc_local(row.get("start"))
    end = _utc_local(row.get("end"))
    if start is None or end is None or end < start:
        return None
    last = start if end == start else end - timedelta(microseconds=1)
    return Event(
        calendar.id,
        calendar.colour,
        subject,
        False,
        start,
        end,
        start.date(),
        last.date(),
        _event_link(row),
        _location_name(row),
    )


def place_label(name):
    """A place name. A link becomes Teams or Online, never the URL."""
    if not isinstance(name, str):
        return ""
    name = name.strip()
    if not name:
        return ""
    if _is_link(name):
        return _link_place(name)
    return name


def _location_name(row):
    """The place's display name. A link becomes Teams or Online, never the URL."""
    value = row.get("location")
    if not isinstance(value, dict):
        return ""
    return place_label(value.get("displayName"))


def _is_link(name):
    lowered = name.lower()
    return "://" in name or lowered.startswith("www.")


def _link_place(name):
    host = _link_host(name)
    if host.endswith("teams.microsoft.com") or host.endswith("teams.live.com"):
        return "Teams"
    return "Online"


def _link_host(name):
    text = name.strip()
    lowered = text.lower()
    if lowered.startswith("www."):
        text = "https://" + text
    else:
        marker = lowered.find("://")
        if marker < 0:
            return ""
        text = text[text.rfind(" ", 0, marker) + 1:]
    host = urlparse(text).hostname
    if not host:
        return ""
    return host.lower().rstrip(".")


def _event_link(row):
    link = row.get("webLink")
    if isinstance(link, str):
        return link
    return ""


def _calendar(row, index):
    if not isinstance(row, dict):
        return None
    calendar_id = row.get("id")
    if not isinstance(calendar_id, str) or not calendar_id:
        return None
    name = row.get("name")
    if not isinstance(name, str) or not name:
        name = "Calendar"
    return CalendarInfo(calendar_id, name, colour_for(row.get("hexColor"), index))


def _date_part(value):
    text = _clock_text(value)
    if text is None:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _utc_local(value):
    text = _clock_text(value)
    if text is None:
        return None
    try:
        naive = datetime.strptime(text, "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        return None
    return naive.replace(tzinfo=timezone.utc).astimezone()


def _clock_text(value):
    if not isinstance(value, dict):
        return None
    text = value.get("dateTime")
    if not isinstance(text, str) or len(text) < 19:
        return None
    return text[:19]


def _allowed(url):
    parsed = urlparse(url)
    return parsed.scheme == "https" and parsed.hostname == _GRAPH


def parse_list(row):
    if not isinstance(row, dict):
        return None
    list_id = row.get("id")
    if not isinstance(list_id, str) or not list_id:
        return None
    name = row.get("displayName")
    if not isinstance(name, str) or not name:
        name = "Tasks"
    return TaskList(list_id, name, row.get("wellknownListName") == "defaultList")


def parse_task(row):
    """An open task. Completed rows are dropped. Keeps due date and reminder time."""
    if not isinstance(row, dict):
        return None
    task_id = row.get("id")
    if not isinstance(task_id, str) or not task_id:
        return None
    if row.get("status") == "completed":
        return None
    title = row.get("title")
    if not isinstance(title, str):
        title = ""
    due, due_at = _parse_due(row.get("dueDateTime"))
    remind = _parse_reminder(row) or due_at
    if due is None and remind is not None:
        due = remind.date()
    return Task(
        task_id,
        title,
        due,
        row.get("importance") == "high",
        remind,
    )


def _parse_due(value):
    """(date | None, local datetime | None) for Graph dueDateTime.

    Exact UTC midnight stays date-only. Non-midnight UTC timestamps (such as
    local midnight written by Microsoft To Do in UTC+N zones, or explicit times)
    are converted to local time so dates are not shifted by a day.
    """
    text = _clock_text(value)
    if text is None:
        return None, None
    tz = str(value.get("timeZone") or "").strip().upper()
    if text[11:19] == "00:00:00":
        try:
            return date.fromisoformat(text[:10]), None
        except ValueError:
            return None, None
    if tz in ("", "UTC", "Z"):
        local = _utc_local(value)
        if local is None:
            return None, None
        if local.hour == 0 and local.minute == 0:
            return local.date(), None
        return local.date(), local
    try:
        naive = datetime.strptime(text, "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        return None, None
    if naive.hour == 0 and naive.minute == 0:
        return naive.date(), None
    return naive.date(), naive.astimezone()


def _parse_reminder(row):
    """Local reminder datetime when reminderDateTime is present and not turned off."""
    if row.get("isReminderOn") is False:
        return None
    value = row.get("reminderDateTime")
    text = _clock_text(value)
    if text is None:
        return None
    tz = str(value.get("timeZone") or "").strip().upper()
    if tz in ("", "UTC", "Z"):
        return _utc_local(value)
    try:
        return datetime.strptime(text, "%Y-%m-%dT%H:%M:%S").astimezone()
    except ValueError:
        return None


def _choose_list(lists, list_id):
    for item in lists:
        if list_id and item.id == list_id:
            return item
    for item in lists:
        if item.default:
            return item
    if lists:
        return lists[0]
    return None


def _open(rows):
    return order_tasks(
        [task for task in (parse_task(row) for row in rows) if task is not None]
    )

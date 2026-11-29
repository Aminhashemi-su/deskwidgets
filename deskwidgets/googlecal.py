"""Read-only Google calendars.

The refresh token is the only Google secret on disk, and it is DPAPI-encrypted.
The access token stays in memory. Nothing here is logged except an error kind
and an HTTP status. The OAuth library is imported only while connecting.
"""

import importlib.util
import json
import os
import sys
import threading
import time
from datetime import date, datetime, timedelta
from urllib.parse import quote, urlparse

from deskwidgets import config, log, schedule, winapi, winhttp
from deskwidgets.graph import CalendarLoad, place_label
from deskwidgets.model import CalendarInfo, Event, colour_for, utc_stamp

PREFIX = "google:"
SCOPE = "https://www.googleapis.com/auth/calendar.readonly"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
LIST_URL = "https://www.googleapis.com/calendar/v3/users/me/calendarList"
_AUTH_URI = "https://accounts.google.com/o/oauth2/auth"
_TOKEN_URI = "https://oauth2.googleapis.com/token"
_CLIENT_SUFFIX = ".apps.googleusercontent.com"
_HOSTS = frozenset(("oauth2.googleapis.com", "www.googleapis.com"))
_LIST_FIELDS = "items(id,summary,backgroundColor),nextPageToken"
_EVENT_FIELDS = "items(status,summary,start,end,location,htmlLink),nextPageToken"
_TIMEOUT = (5, 15)
_LIST_TTL = 3600.0


class Fetch:
    def __init__(self, kind, load=None, status=0):
        self.kind = kind
        self.load = load
        self.status = status if isinstance(status, int) and not isinstance(status, bool) else 0


class GoogleCal:
    def __init__(self, session, client_file=None, token_file=None):
        self._session = session
        self._client_file = client_file or client_path()
        self._token_file = token_file or token_path()
        self._config = None
        self.refresh = read_refresh(self._token_file)
        self._access = None
        self._access_until = 0.0
        self._transport = None
        self._fail_status = 0
        self._lock = threading.Lock()
        self.auth_lost = False
        self._calendars = None
        self._calendars_at = 0.0

    def clear_cache(self):
        """Drop the cached calendar list."""
        self._calendars = None
        self._calendars_at = 0.0

    def client(self):
        """The checked client file, or None when Google is not set up."""
        if self._config is None:
            if winapi.is_packaged() and not _google_library_present():
                return None
            self._config = load_client(self._client_file)
        return self._config

    def menu_state(self, connecting=False):
        if self.client() is None:
            return None
        if connecting:
            return "connecting"
        if self.refresh:
            return "disconnect"
        if self.auth_lost:
            return "reconnect"
        return "connect"

    def remember(self, refresh):
        """Keep a new refresh token in memory and, encrypted, on disk."""
        with self._lock:
            self._store_refresh(refresh)
            self._access = None
            self._access_until = 0.0

    def clear(self):
        """Forget Google on this PC. The caller revokes the token separately."""
        with self._lock:
            self._drop_saved()
            self.auth_lost = False
            self._calendars = None
            self._calendars_at = 0.0

    def start_connect(self, post, done):
        """Browser sign-in on its own daemon thread. `done(token)` runs on the Tk thread."""
        config = self.client()
        if config is None:
            return False

        def run():
            token = _browser_refresh(config)
            post(lambda _value, _error, found=token: done(found))

        threading.Thread(target=run, name="desk-google", daemon=True).start()
        return True

    def fetch(self, start_naive, end_naive, hidden, reuse_list=False):
        """Calendars and events for this range. Never raises for a Google failure."""
        try:
            return self._fetch(start_naive, end_naive, hidden, reuse_list=reuse_list)
        except Exception:
            log.record("google_error", 0)
            return Fetch("error")

    def _fetch(self, start_naive, end_naive, hidden, reuse_list=False):
        if self.client() is None or not self.refresh:
            return Fetch("skip")
        access = self._ensure_access()
        if access is None:
            if self.auth_lost:
                return Fetch("reconnect", status=self._fail_status)
            return Fetch("error", status=self._fail_status)
        now = time.monotonic()
        if (
            reuse_list
            and self._calendars is not None
            and (now - self._calendars_at) < _LIST_TTL
        ):
            calendars = list(self._calendars)
        else:
            calendars, status = self._calendar_list(access)
            if calendars is None:
                self._log_status(status)
                return Fetch("error", status=status)
            self._calendars = tuple(calendars)
            self._calendars_at = now
        start = utc_stamp(start_naive)
        end = utc_stamp(end_naive)
        hidden = set(hidden or ())
        events = []
        shown = 0
        failed = 0
        last_status = 0
        for calendar in calendars:
            if calendar.id in hidden:
                continue
            shown += 1
            rows, row_status = self._events(access, calendar, start, end)
            if rows is None:
                failed += 1
                last_status = row_status
                self._log_status(row_status)
                continue
            for row in rows:
                event = parse_event(row, calendar)
                if event is not None:
                    events.append(event)
        if shown and failed == shown:
            return Fetch("error", status=last_status)
        events.sort(key=lambda event: event.sort_key())
        return Fetch("ok", CalendarLoad(calendars, events, ()))

    def revoke(self, token):
        """Best effort. A failure still leaves the token deleted locally."""
        if not isinstance(token, str) or not token:
            return
        try:
            self._request("POST", REVOKE_URL, None, None, {"token": token})
        except Exception:
            return

    def _store_refresh(self, refresh):
        if not isinstance(refresh, str) or not refresh:
            raise ValueError("refresh")
        write_refresh(self._token_file, refresh)
        self.refresh = refresh
        self.auth_lost = False

    def _drop_saved(self):
        self.refresh = None
        self._access = None
        self._access_until = 0.0
        _delete(self._token_file)

    def _ensure_access(self):
        """An access token. A sign-in that lands during the exchange is retried once."""
        for attempt in range(2):
            with self._lock:
                now = time.monotonic()
                cached = self._access if self._access and now < self._access_until else None
                refresh = self.refresh
            if cached:
                return cached
            form = _token_form(self.client(), refresh)
            if form is None:
                log.record("google_token", 0)
                return self._fail(0)
            response = self._request("POST", TOKEN_URL, None, None, form)
            with self._lock:
                if self.refresh != refresh:
                    retry = bool(self.refresh) and attempt == 0
                    raced = True
                    outcome = None
                else:
                    raced = False
                    retry = False
                    outcome = self._accept_token(response, refresh, now)
            if raced:
                # The in-flight grant belongs to the refresh token we started with.
                log.record("google_race", 0)
                if retry:
                    continue
                return self._fail(0)
            return outcome
        return self._fail(0)

    def _fail(self, status):
        self._fail_status = status if isinstance(status, int) and not isinstance(status, bool) else 0
        return None

    def _accept_token(self, response, refresh, now):
        """Store the access token. The caller holds the lock."""
        if response is None:
            log.record(self._transport or "google_net", 0)
            return self._fail(0)
        if response.status_code != 200:
            if _oauth_error(response) == "invalid_grant":
                log.record("google_auth", response.status_code)
                self._drop_saved()
                self.auth_lost = True
                return self._fail(response.status_code)
            log.record("google", response.status_code)
            return self._fail(response.status_code)
        access, expires, rotated = _token_payload(response)
        if access is None:
            log.record("google_token", response.status_code)
            return self._fail(response.status_code)
        if rotated and rotated != refresh:
            try:
                self._store_refresh(rotated)
            except OSError:
                self.refresh = rotated
                log.record("google_token", 0)
        self._access = access
        seconds = 300 if expires is None else expires
        self._access_until = now + max(0, seconds - 60)
        self.auth_lost = False
        return access

    def _log_status(self, status):
        """HTTP statuses stay `google`. No response is a transport failure."""
        if status == 0:
            log.record(self._transport or "google_net", 0)
            return
        log.record("google", status)

    def _calendar_list(self, access):
        return self._pages(
            LIST_URL,
            access,
            {"fields": _LIST_FIELDS},
            lambda row, index: _calendar(row, index),
        )

    def _events(self, access, calendar, start, end):
        raw = raw_id(calendar.id)
        if raw is None:
            self._transport = "google_error"
            return None, 0
        url = "https://www.googleapis.com/calendar/v3/calendars/{0}/events".format(
            quote(raw, safe="")
        )
        rows, status = self._pages(
            url,
            access,
            {
                "timeMin": start,
                "timeMax": end,
                "singleEvents": "true",
                "orderBy": "startTime",
                "maxResults": "250",
                "fields": _EVENT_FIELDS,
            },
            lambda row, _index: row,
        )
        return rows, status

    def _pages(self, url, access, params, parse):
        rows = []
        seen = set()
        query = dict(params)
        while True:
            response = self._request("GET", url, access, query, None)
            if response is None:
                return None, 0
            if response.status_code == 401:
                self._access = None
                self._access_until = 0.0
            if response.status_code != 200:
                return None, response.status_code
            try:
                payload = response.json()
            except ValueError:
                return None, response.status_code
            if not isinstance(payload, dict):
                return None, response.status_code
            items = payload.get("items")
            if isinstance(items, list):
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    parsed = parse(item, len(rows))
                    if parsed is not None:
                        rows.append(parsed)
            page = payload.get("nextPageToken")
            if not isinstance(page, str) or not page or page in seen:
                return rows, 200
            seen.add(page)
            query = dict(params)
            query["pageToken"] = page

    def _request(self, method, url, token, params, form):
        self._transport = None
        if not allowed(url):
            self._transport = "google_error"
            return None
        headers = {"Accept": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        kwargs = {"headers": headers, "timeout": _TIMEOUT, "allow_redirects": False}
        if params is not None:
            kwargs["params"] = params
        if form is not None:
            kwargs["data"] = form
        try:
            return self._session.request(method, url, **kwargs)
        except (winhttp.HttpError, OSError):
            self._transport = "google_net"
            return None


_google_library = None


def _google_library_present():
    """find_spec probes the disk; the answer cannot change while the app runs."""
    global _google_library
    if _google_library is None:
        _google_library = importlib.util.find_spec("google_auth_oauthlib") is not None
    return _google_library


def folder():
    root = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(root, config.APP_NAME)


def client_path():
    return os.path.join(folder(), "google_client.json")


def token_path():
    return os.path.join(folder(), "google_token.bin")


def load_client(file):
    """The installed-app client, or None when the file is missing or not ours."""
    try:
        with open(file, encoding="utf-8") as handle:
            raw = json.load(handle)
    except (OSError, ValueError, UnicodeError):
        return None
    if not isinstance(raw, dict):
        return None
    installed = raw.get("installed")
    if not isinstance(installed, dict):
        return None
    client_id = installed.get("client_id")
    if not isinstance(client_id, str) or not client_id.endswith(_CLIENT_SUFFIX):
        return None
    if installed.get("auth_uri") != _AUTH_URI or installed.get("token_uri") != _TOKEN_URI:
        return None
    secret = installed.get("client_secret")
    if secret is not None and not isinstance(secret, str):
        return None
    cleaned = {
        "client_id": client_id,
        "auth_uri": _AUTH_URI,
        "token_uri": _TOKEN_URI,
    }
    if isinstance(secret, str) and secret:
        cleaned["client_secret"] = secret
    redirects = installed.get("redirect_uris")
    if isinstance(redirects, list) and redirects and all(_loopback(item) for item in redirects):
        cleaned["redirect_uris"] = list(redirects)
    return {"installed": cleaned}


def write_refresh(file, token):
    blob = winapi.protect(token.encode("utf-8"))
    folder_name = os.path.dirname(file)
    if folder_name:
        os.makedirs(folder_name, exist_ok=True)
    temporary = file + ".tmp"
    with open(temporary, "wb") as handle:
        handle.write(blob)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, file)


def read_refresh(file):
    try:
        with open(file, "rb") as handle:
            blob = handle.read()
    except OSError:
        return None
    if not blob:
        return None
    try:
        raw = winapi.unprotect(blob)
    except OSError:
        return None
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        return None
    if not text or "\x00" in text or "\n" in text or "\r" in text:
        return None
    return text


def allowed(url):
    """True only for https on the two Google API hosts."""
    if not isinstance(url, str) or not url:
        return False
    parsed = urlparse(url)
    if parsed.username or parsed.password:
        return False
    return parsed.scheme == "https" and parsed.hostname in _HOSTS


def menu_label(state):
    """The card-menu item for this Google state, and whether it can be clicked."""
    if state == "connect":
        return "Connect Google Calendar\u2026", "normal"
    if state == "connecting":
        return "Connecting Google\u2026", "disabled"
    if state == "reconnect":
        return "Reconnect Google Calendar\u2026", "normal"
    if state == "disconnect":
        return "Disconnect Google", "normal"
    return None, "disabled"


def is_google(calendar_id):
    return isinstance(calendar_id, str) and calendar_id.startswith(PREFIX)


def raw_id(calendar_id):
    if not is_google(calendar_id):
        return None
    raw = calendar_id[len(PREFIX):]
    if not raw:
        return None
    return raw


def next_google(previous, result, clear):
    """Which Google events to keep. An error keeps the last ones; a revoked token drops them."""
    if result is None or result.kind == "skip":
        return None if clear else previous
    if result.kind == "ok":
        return result.load
    if result.kind == "reconnect":
        return None
    if clear:
        return None
    return previous


def merge_loads(outlook, google):
    """One list for the card. Either side may be missing."""
    if outlook is None and google is None:
        return None
    calendars = []
    events = []
    if outlook is not None:
        calendars.extend(outlook.calendars)
        events.extend(outlook.events)
    if google is not None:
        calendars.extend(google.calendars)
        events.extend(google.events)
    events.sort(key=lambda event: event.sort_key())
    failed = ()
    if outlook is not None and google is None:
        failed = outlook.failed
    return CalendarLoad(calendars, events, failed)


def present(outlook_ok, outlook, google):
    """What the card should show. One side failing does not hide the other."""
    if outlook_ok and outlook is not None:
        return "ok", merge_loads(outlook, google)
    if _useful(outlook):
        return "stale", merge_loads(outlook, google)
    if _useful(google):
        return "ok", merge_loads(None, google)
    return "err", None


def calendar_wait(outlook_ok, google, fails, status, retry_after, normal):
    """(seconds, failure count) for the shared calendar timer.

    A Google failure waits 1, 2, 5, then 10 minutes even when Outlook succeeded.
    Skip means Google is not connected, so Outlook decides. When the attempted
    side succeeds, the climb clears.
    """
    if google is not None and google.kind not in ("ok", "skip"):
        return schedule.next_delay(False, fails, google.status, None, normal)
    return schedule.next_delay(bool(outlook_ok), fails, status, retry_after, normal)


def parse_event(row, calendar):
    """One Google event. Cancelled rows are dropped. The end of an all-day event is exclusive."""
    if not isinstance(row, dict) or row.get("status") == "cancelled":
        return None
    subject = row.get("summary")
    if not isinstance(subject, str):
        subject = ""
    start = row.get("start") if isinstance(row.get("start"), dict) else {}
    end = row.get("end") if isinstance(row.get("end"), dict) else {}
    link = row.get("htmlLink") if isinstance(row.get("htmlLink"), str) else ""
    place = place_label(row.get("location"))
    start_day = _day(start.get("date"))
    end_day = _day(end.get("date"))
    if start_day is not None or end_day is not None:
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
            link,
            place,
        )
    start_at = _offset_local(start.get("dateTime"))
    end_at = _offset_local(end.get("dateTime"))
    if start_at is None or end_at is None or end_at < start_at:
        return None
    last = start_at if end_at == start_at else end_at - timedelta(microseconds=1)
    return Event(
        calendar.id,
        calendar.colour,
        subject,
        False,
        start_at,
        end_at,
        start_at.date(),
        last.date(),
        link,
        place,
    )


def _useful(load):
    return load is not None and bool(load.calendars or load.events)


def _calendar(row, index):
    raw = row.get("id")
    if not isinstance(raw, str) or not raw or raw.startswith(PREFIX):
        return None
    name = row.get("summary")
    if not isinstance(name, str) or not name:
        name = "Calendar"
    return CalendarInfo(PREFIX + raw, name, colour_for(row.get("backgroundColor"), index))


def _day(value):
    if not isinstance(value, str) or len(value) < 10:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _offset_local(value):
    if not isinstance(value, str) or not value:
        return None
    text = value[:-1] + "+00:00" if value.endswith(("Z", "z")) else value
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone()


def _token_form(config, refresh):
    if not isinstance(config, dict) or not isinstance(refresh, str) or not refresh:
        return None
    installed = config.get("installed")
    if not isinstance(installed, dict):
        return None
    client_id = installed.get("client_id")
    if not isinstance(client_id, str) or not client_id:
        return None
    form = {
        "grant_type": "refresh_token",
        "refresh_token": refresh,
        "client_id": client_id,
    }
    secret = installed.get("client_secret")
    if isinstance(secret, str) and secret:
        form["client_secret"] = secret
    return form


def _token_payload(response):
    try:
        payload = response.json()
    except ValueError:
        return None, None, None
    if not isinstance(payload, dict):
        return None, None, None
    access = payload.get("access_token")
    if not isinstance(access, str) or not access:
        return None, None, None
    expires = payload.get("expires_in")
    if isinstance(expires, bool) or not isinstance(expires, int) or expires < 0:
        expires = None
    rotated = payload.get("refresh_token")
    if not isinstance(rotated, str) or not rotated:
        rotated = None
    return access, expires, rotated


def _oauth_error(response):
    try:
        payload = response.json()
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    error = payload.get("error")
    if error == "invalid_grant":
        return error
    return None


def _loopback(item):
    if not isinstance(item, str) or not item:
        return False
    parsed = urlparse(item)
    if parsed.username or parsed.password:
        return False
    return parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "localhost")


def _delete(file):
    try:
        os.remove(file)
    except OSError:
        pass
    try:
        os.remove(file + ".tmp")
    except OSError:
        pass


def _browser_refresh(config):
    """The system browser and a loopback redirect. Runs off the Tk thread."""
    try:
        _quiet_for_browser()
        import copy
        from google_auth_oauthlib.flow import InstalledAppFlow

        flow = InstalledAppFlow.from_client_config(
            copy.deepcopy(config),
            scopes=[SCOPE],
            autogenerate_code_verifier=True,
        )
        creds = flow.run_local_server(
            host="127.0.0.1",
            port=0,
            open_browser=True,
            timeout_seconds=300,
            authorization_prompt_message="",
            access_type="offline",
            prompt="consent",
        )
        token = getattr(creds, "refresh_token", None)
        if isinstance(token, str) and token:
            return token
    except Exception:
        log.record("google_connect")
        return None
    log.record("google_connect")
    return None


def _quiet_for_browser():
    """pythonw has no console. The sign-in URL and the callback must not be printed."""
    import logging

    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    for name in ("google_auth_oauthlib", "google.auth", "oauthlib", "requests_oauthlib"):
        logger = logging.getLogger(name)
        logger.addHandler(logging.NullHandler())
        logger.propagate = False

"""Native Windows HTTPS client over signed winhttp.dll (Schannel TLS + OS root store).

Avoids loading requests, urllib3, charset_normalizer, certifi, idna, and OpenSSL (~16 MB saved)
while keeping strict TLS 1.2/1.3 verification via Windows Schannel and the OS root store, HTTP/2,
automatic gzip decompression, Windows proxy support, and zero redirect/header/token leakage.
"""

import ctypes
import json
import threading
from ctypes import wintypes
from urllib.parse import urlencode, urlparse

_winhttp = ctypes.WinDLL("winhttp", use_last_error=True)

_HINTERNET = ctypes.c_void_p

WINHTTP_ACCESS_TYPE_DEFAULT_PROXY = 0
WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY = 4
WINHTTP_FLAG_SECURE = 0x00800000

WINHTTP_OPTION_DISABLE_FEATURE = 63
WINHTTP_DISABLE_REDIRECTS = 0x00000002
WINHTTP_OPTION_SECURE_PROTOCOLS = 84
WINHTTP_FLAG_SECURE_PROTOCOL_TLS1_2 = 0x00000800
WINHTTP_FLAG_SECURE_PROTOCOL_TLS1_3 = 0x00002000
WINHTTP_OPTION_DECOMPRESSION = 118
WINHTTP_DECOMPRESSION_FLAG_ALL = 0x00000003
WINHTTP_OPTION_ENABLE_HTTP_PROTOCOL = 133
WINHTTP_PROTOCOL_FLAG_HTTP2 = 0x1

WINHTTP_QUERY_STATUS_CODE = 19
WINHTTP_QUERY_RAW_HEADERS_CRLF = 22
WINHTTP_QUERY_FLAG_NUMBER = 0x20000000

WINHTTP_ADDREQ_FLAG_ADD = 0x20000000
WINHTTP_ADDREQ_FLAG_REPLACE = 0x80000000

ERROR_INSUFFICIENT_BUFFER = 122

_USER_AGENT = "DeskWidgets/1.0"
_MAX_BODY = 16 * 1024 * 1024
_READ_CHUNK = 65536


def _bind():
    _winhttp.WinHttpOpen.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.DWORD,
    ]
    _winhttp.WinHttpOpen.restype = _HINTERNET

    _winhttp.WinHttpCloseHandle.argtypes = [_HINTERNET]
    _winhttp.WinHttpCloseHandle.restype = wintypes.BOOL

    _winhttp.WinHttpSetTimeouts.argtypes = [
        _HINTERNET,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
    ]
    _winhttp.WinHttpSetTimeouts.restype = wintypes.BOOL

    _winhttp.WinHttpSetOption.argtypes = [
        _HINTERNET,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    _winhttp.WinHttpSetOption.restype = wintypes.BOOL

    _winhttp.WinHttpConnect.argtypes = [
        _HINTERNET,
        wintypes.LPCWSTR,
        wintypes.WORD,
        wintypes.DWORD,
    ]
    _winhttp.WinHttpConnect.restype = _HINTERNET

    _winhttp.WinHttpOpenRequest.argtypes = [
        _HINTERNET,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    _winhttp.WinHttpOpenRequest.restype = _HINTERNET

    _winhttp.WinHttpAddRequestHeaders.argtypes = [
        _HINTERNET,
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
    ]
    _winhttp.WinHttpAddRequestHeaders.restype = wintypes.BOOL

    _winhttp.WinHttpSendRequest.argtypes = [
        _HINTERNET,
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_size_t,
    ]
    _winhttp.WinHttpSendRequest.restype = wintypes.BOOL

    _winhttp.WinHttpReceiveResponse.argtypes = [_HINTERNET, ctypes.c_void_p]
    _winhttp.WinHttpReceiveResponse.restype = wintypes.BOOL

    _winhttp.WinHttpQueryHeaders.argtypes = [
        _HINTERNET,
        wintypes.DWORD,
        wintypes.LPCWSTR,
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(wintypes.DWORD),
    ]
    _winhttp.WinHttpQueryHeaders.restype = wintypes.BOOL

    _winhttp.WinHttpQueryDataAvailable.argtypes = [
        _HINTERNET,
        ctypes.POINTER(wintypes.DWORD),
    ]
    _winhttp.WinHttpQueryDataAvailable.restype = wintypes.BOOL

    _winhttp.WinHttpReadData.argtypes = [
        _HINTERNET,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    _winhttp.WinHttpReadData.restype = wintypes.BOOL


_bind()


class HttpError(OSError):
    """Transport error. Never carries URLs, headers, or tokens in its message."""


class Headers:
    """Case-insensitive HTTP header lookup."""

    __slots__ = ("_map",)

    def __init__(self, pairs=()):
        self._map = {}
        for key, value in pairs:
            self._map[key.lower()] = value

    def get(self, key, default=None):
        return self._map.get(key.lower(), default)

    def __contains__(self, key):
        return key.lower() in self._map

    def __len__(self):
        return len(self._map)


class Response:
    """Minimal requests.Response-compatible result."""

    __slots__ = ("status_code", "headers", "content")

    def __init__(self, status_code, headers, content):
        self.status_code = int(status_code)
        self.headers = headers
        self.content = content

    def json(self):
        try:
            text = self.content.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError("invalid utf-8") from exc
        return json.loads(text)


class Session:
    """Pooled HTTPS-only WinHTTP session. Thread-safe; lazy-opens native handle on first call."""

    def __init__(self):
        self._lock = threading.Lock()
        self._session = None
        self._connections = {}
        self._in_flight = 0
        self._closing = False

    def request(
        self,
        method,
        url,
        *,
        params=None,
        headers=None,
        data=None,
        json=None,
        timeout=(5, 15),
        allow_redirects=False,
    ):
        verb = _safe_token(method, "method").upper()
        host, port, target = _parse_https_url(url, params)
        req_headers, body = _encode_payload(headers, data, json)
        connect_ms, read_ms = _timeout_ms(timeout)
        conn = self._acquire_connection(host, port)
        try:
            req = _winhttp.WinHttpOpenRequest(
                conn,
                verb,
                target,
                None,
                None,
                None,
                WINHTTP_FLAG_SECURE,
            )
            if not req:
                raise HttpError(f"winhttp_open_req_{ctypes.get_last_error()}")
            try:
                _winhttp.WinHttpSetTimeouts(req, connect_ms, connect_ms, read_ms, read_ms)
                if not allow_redirects:
                    if not _set_dword_option(
                        req, WINHTTP_OPTION_DISABLE_FEATURE, WINHTTP_DISABLE_REDIRECTS
                    ):
                        raise HttpError(f"winhttp_noredir_{ctypes.get_last_error()}")
                for name, value in req_headers:
                    line = f"{name}: {value}"
                    if not _winhttp.WinHttpAddRequestHeaders(
                        req,
                        line,
                        wintypes.DWORD(-1).value,
                        WINHTTP_ADDREQ_FLAG_ADD | WINHTTP_ADDREQ_FLAG_REPLACE,
                    ):
                        raise HttpError(f"winhttp_hdr_{ctypes.get_last_error()}")
                if body:
                    buf = ctypes.create_string_buffer(body, len(body))
                    ok = _winhttp.WinHttpSendRequest(
                        req, None, 0, buf, len(body), len(body), 0
                    )
                else:
                    ok = _winhttp.WinHttpSendRequest(req, None, 0, None, 0, 0, 0)
                if not ok:
                    raise HttpError(f"winhttp_send_{ctypes.get_last_error()}")
                if not _winhttp.WinHttpReceiveResponse(req, None):
                    raise HttpError(f"winhttp_recv_{ctypes.get_last_error()}")
                status = _query_status(req)
                resp_headers = _query_headers(req)
                content = _read_body(req)
                return Response(status, resp_headers, content)
            finally:
                _winhttp.WinHttpCloseHandle(req)
        finally:
            self._release_connection()

    def close(self):
        conns = []
        sess = None
        with self._lock:
            self._closing = True
            if self._in_flight == 0:
                conns = list(self._connections.values())
                self._connections.clear()
                sess = self._session
                self._session = None
        for handle in conns:
            _winhttp.WinHttpCloseHandle(handle)
        if sess:
            _winhttp.WinHttpCloseHandle(sess)

    def _ensure_session(self):
        if self._session is not None:
            return self._session
        handle = _winhttp.WinHttpOpen(
            _USER_AGENT,
            WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY,
            None,
            None,
            0,
        )
        if not handle:
            handle = _winhttp.WinHttpOpen(
                _USER_AGENT,
                WINHTTP_ACCESS_TYPE_DEFAULT_PROXY,
                None,
                None,
                0,
            )
        if not handle:
            raise HttpError(f"winhttp_open_{ctypes.get_last_error()}")
        # Enforce TLS 1.2+ (fallback to TLS 1.2 if TLS 1.3 flag is not accepted by older build).
        tls_ok = _set_dword_option(
            handle,
            WINHTTP_OPTION_SECURE_PROTOCOLS,
            WINHTTP_FLAG_SECURE_PROTOCOL_TLS1_2 | WINHTTP_FLAG_SECURE_PROTOCOL_TLS1_3,
        ) or _set_dword_option(
            handle,
            WINHTTP_OPTION_SECURE_PROTOCOLS,
            WINHTTP_FLAG_SECURE_PROTOCOL_TLS1_2,
        )
        if not tls_ok:
            err = ctypes.get_last_error()
            _winhttp.WinHttpCloseHandle(handle)
            raise HttpError(f"winhttp_tls_{err}")
        _set_dword_option(handle, WINHTTP_OPTION_DECOMPRESSION, WINHTTP_DECOMPRESSION_FLAG_ALL)
        _set_dword_option(handle, WINHTTP_OPTION_ENABLE_HTTP_PROTOCOL, WINHTTP_PROTOCOL_FLAG_HTTP2)
        self._session = handle
        return handle

    def _acquire_connection(self, host, port):
        key = (host.lower(), int(port))
        with self._lock:
            if self._closing:
                raise HttpError("winhttp_closed")
            existing = self._connections.get(key)
            if existing is None:
                session = self._ensure_session()
                existing = _winhttp.WinHttpConnect(session, host, int(port), 0)
                if not existing:
                    raise HttpError(f"winhttp_connect_{ctypes.get_last_error()}")
                self._connections[key] = existing
            self._in_flight += 1
            return existing

    def _release_connection(self):
        conns = []
        sess = None
        with self._lock:
            self._in_flight = max(0, self._in_flight - 1)
            if self._closing and self._in_flight == 0:
                conns = list(self._connections.values())
                self._connections.clear()
                sess = self._session
                self._session = None
        for handle in conns:
            _winhttp.WinHttpCloseHandle(handle)
        if sess:
            _winhttp.WinHttpCloseHandle(sess)


def _set_dword_option(handle, option, value):
    raw = wintypes.DWORD(int(value))
    return bool(
        _winhttp.WinHttpSetOption(handle, option, ctypes.byref(raw), ctypes.sizeof(raw))
    )


def _safe_token(value, label):
    if (
        not isinstance(value, str)
        or not value
        or any(ord(c) < 0x20 or ord(c) >= 0x7F for c in value)
    ):
        raise HttpError(f"invalid_{label}")
    return value


def _safe_header_name(value):
    name = _safe_token(value, "header_name")
    if ":" in name or any(c.isspace() for c in name):
        raise HttpError("invalid_header_name")
    return name


def _parse_https_url(url, params):
    if not isinstance(url, str) or not url or any(c in url for c in "\r\n\x00"):
        raise HttpError("invalid_url")
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise HttpError("disallowed_url")
    try:
        port = parsed.port or 443
    except ValueError as exc:
        raise HttpError("invalid_port") from exc
    if not (1 <= port <= 65535):
        raise HttpError("invalid_port")
    path = parsed.path or "/"
    query = parsed.query
    if params:
        extra = urlencode(params, doseq=True)
        query = f"{query}&{extra}" if query else extra
    target = f"{path}?{query}" if query else path
    return parsed.hostname, port, target


def _encode_payload(headers, data, json_body):
    out = []
    has_content_type = False
    if headers:
        for name, value in headers.items():
            k = _safe_header_name(str(name))
            v = _safe_token(str(value), "header_value")
            if k.lower() == "content-type":
                has_content_type = True
            out.append((k, v))
    body = b""
    if json_body is not None:
        body = json.dumps(json_body, separators=(",", ":")).encode("utf-8")
        if not has_content_type:
            out.append(("Content-Type", "application/json; charset=utf-8"))
    elif data is not None:
        if isinstance(data, bytes):
            body = data
        elif isinstance(data, str):
            body = data.encode("utf-8")
        elif isinstance(data, dict):
            body = urlencode(data, doseq=True).encode("utf-8")
            if not has_content_type:
                out.append(("Content-Type", "application/x-www-form-urlencoded"))
        else:
            raise HttpError("invalid_body")
    return out, body


def _timeout_ms(timeout):
    if isinstance(timeout, (tuple, list)) and len(timeout) == 2:
        connect_s, read_s = timeout
    elif isinstance(timeout, (int, float)):
        connect_s = read_s = timeout
    else:
        connect_s, read_s = 5, 15
    return max(100, int(float(connect_s) * 1000)), max(100, int(float(read_s) * 1000))


def _query_status(req):
    status = wintypes.DWORD(0)
    size = wintypes.DWORD(ctypes.sizeof(status))
    ok = _winhttp.WinHttpQueryHeaders(
        req,
        WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER,
        None,
        ctypes.byref(status),
        ctypes.byref(size),
        None,
    )
    if not ok:
        raise HttpError(f"winhttp_status_{ctypes.get_last_error()}")
    return int(status.value)


def _query_headers(req):
    size = wintypes.DWORD(0)
    _winhttp.WinHttpQueryHeaders(
        req, WINHTTP_QUERY_RAW_HEADERS_CRLF, None, None, ctypes.byref(size), None
    )
    err = ctypes.get_last_error()
    if err != ERROR_INSUFFICIENT_BUFFER or size.value == 0:
        return Headers()
    buf = ctypes.create_unicode_buffer(size.value // 2 + 1)
    size = wintypes.DWORD(ctypes.sizeof(buf))
    ok = _winhttp.WinHttpQueryHeaders(
        req, WINHTTP_QUERY_RAW_HEADERS_CRLF, None, buf, ctypes.byref(size), None
    )
    if not ok:
        return Headers()
    return _parse_raw_headers(buf.value)


def _parse_raw_headers(raw_text):
    pairs = []
    for line in raw_text.splitlines()[1:]:
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip()
        if key:
            pairs.append((key, value.strip()))
    return Headers(pairs)


def _read_body(req):
    chunks = []
    total = 0
    avail = wintypes.DWORD(0)
    while True:
        if not _winhttp.WinHttpQueryDataAvailable(req, ctypes.byref(avail)):
            raise HttpError(f"winhttp_avail_{ctypes.get_last_error()}")
        remaining = int(avail.value)
        if remaining == 0:
            break
        while remaining > 0:
            want = min(remaining, _READ_CHUNK)
            if total + want > _MAX_BODY:
                raise HttpError("winhttp_too_large")
            buf = ctypes.create_string_buffer(want)
            read = wintypes.DWORD(0)
            if not _winhttp.WinHttpReadData(req, buf, want, ctypes.byref(read)):
                raise HttpError(f"winhttp_read_{ctypes.get_last_error()}")
            got = int(read.value)
            if got == 0:
                remaining = 0
                break
            chunks.append(buf.raw[:got])
            total += got
            remaining -= got
    return b"".join(chunks)

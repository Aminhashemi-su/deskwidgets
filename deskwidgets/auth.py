"""Windows Account Manager (WAM) broker auth via pymsalruntime directly.

Calls Microsoft's signed pymsalruntime broker runtime directly without importing
the pure-Python msal wrapper, PyJWT, cryptography, or requests (~6 MB + ~16 MB
saved, and no blocking startup OIDC HTTP call on the Tk thread).

Tokens stay in memory only; Windows' WAM broker keeps refresh tokens securely.
PII logging is explicitly disabled.
"""

import json
import os
import threading
import time

import pymsalruntime

from deskwidgets import config, log

# MSAL.cpp requires a non-empty redirect_uri on auth parameters; Windows WAM
# still enforces the registered ms-appx-web://Microsoft.AAD.BrokerPlugin/<id> URI.
_BROKER_REDIRECT_URI = "https://login.microsoftonline.com/common/oauth2/nativeclient"
_SKU = "MSAL.Python"
_SKU_VER = "1.39.0"
_TOKEN_SKEW_SEC = 120
_SILENT_TIMEOUT_SEC = 30.0
_INTERACTIVE_TIMEOUT_SEC = 300.0

_RECOVERABLE_INTERACTIVE = frozenset((
    pymsalruntime.Response_Status.Status_InteractionRequired,
    pymsalruntime.Response_Status.Status_AccountUnusable,
    pymsalruntime.Response_Status.Status_AccountNotFound,
    pymsalruntime.Response_Status.Status_UserSwitch,
    pymsalruntime.Response_Status.Status_AccountSwitch,
))


class Auth:
    def __init__(self):
        self._lock = threading.Lock()
        self._gen = 0
        self._account_id = None
        self._username = None
        self._access_token = None
        self._access_until = 0.0
        self._pii_off = False

    def silent_token(self, force_refresh=False):
        stale_token = None
        with self._lock:
            if force_refresh:
                stale_token = self._access_token
                self._access_token = None
                self._access_until = 0.0
            elif self._access_token and time.monotonic() < self._access_until:
                return self._access_token
            account_id = self._account_id
            gen = self._gen
        if not account_id:
            return None
        self._ensure_pii_off()
        corr_id = _correlation_id()
        account = _read_account(account_id, corr_id)
        if account is None:
            return None
        params = _auth_params(renew_token=stale_token)
        cb = pymsalruntime.CallbackData()
        pymsalruntime.acquire_token_silently(
            params, corr_id, account, lambda res, data=cb: data.complete(res)
        )
        if not cb.signal.wait(_SILENT_TIMEOUT_SEC):
            log.record("auth_timeout")
            return None
        return self._accept(cb.result, gen)

    def startup_token(self, hwnd):
        """Silent broker sign-in. Never opens a window."""
        del hwnd
        with self._lock:
            has_account = self._account_id is not None
            gen = self._gen
        if has_account:
            return self.silent_token()
        self._ensure_pii_off()
        result = _signin_silently()
        return self._accept(result, gen)

    def interactive_token(self, hwnd):
        """Silent broker attempt first; falls back to Windows account picker owned by hwnd."""
        with self._lock:
            gen = self._gen
        self._ensure_pii_off()
        silent = _signin_silently()
        token = self._accept(silent, gen)
        if token:
            return token
        err = silent.get_error() if silent is not None else None
        if err is not None and err.get_status() not in _RECOVERABLE_INTERACTIVE:
            return None
        params = _auth_params()
        cb = pymsalruntime.CallbackData(is_interactive=True)
        parent = int(hwnd) if hwnd else (
            pymsalruntime.get_console_window() or pymsalruntime.get_desktop_window()
        )
        pymsalruntime.signin_interactively(
            parent,
            params,
            _correlation_id(),
            None,
            lambda res, data=cb: data.complete(res),
        )
        if not cb.signal.wait(_INTERACTIVE_TIMEOUT_SEC):
            log.record("auth_timeout")
            return None
        return self._accept(cb.result, gen)

    def account_name(self):
        """Menu label only. Callers must not log or store it."""
        with self._lock:
            name = self._username
        if not isinstance(name, str):
            return None
        cleaned = " ".join(name.split())
        return cleaned[:80] if cleaned else None

    def sign_out(self):
        """Drop in-memory session and sign out silently in the Windows broker."""
        with self._lock:
            self._gen += 1
            account_id = self._account_id
            self._account_id = None
            self._username = None
            self._access_token = None
            self._access_until = 0.0
        if not account_id:
            return
        try:
            self._ensure_pii_off()
            corr_id = _correlation_id()
            account = _read_account(account_id, corr_id)
            if account is None:
                return
            cb = pymsalruntime.CallbackData()
            pymsalruntime.signout_silently(
                config.CLIENT_ID,
                corr_id,
                account,
                lambda res, data=cb: data.complete(res),
            )
            cb.signal.wait(_SILENT_TIMEOUT_SEC)
        except Exception as exc:
            log.record(type(exc).__name__)

    def _ensure_pii_off(self):
        if self._pii_off:
            return
        try:
            pymsalruntime.set_is_pii_enabled(0)
        except Exception:
            pass
        self._pii_off = True

    def _accept(self, result, gen):
        if result is None or result.get_error():
            return None
        token = result.get_access_token()
        if not isinstance(token, str) or not token:
            return None
        expiry = result.get_access_token_expiry_time()
        if isinstance(expiry, (int, float)) and expiry > 0:
            ttl = max(0.0, float(expiry) - time.time() - _TOKEN_SKEW_SEC)
        else:
            ttl = 300.0
        until = time.monotonic() + ttl
        account = result.get_account()
        account_id = account.get_account_id() if account is not None else None
        username = _extract_username(account, result)
        with self._lock:
            if gen != self._gen:
                return None
            if account_id:
                self._account_id = account_id
            if username:
                self._username = username
            self._access_token = token
            self._access_until = until
        return token


def _auth_params(renew_token=None):
    params = pymsalruntime.MSALRuntimeAuthParameters(config.CLIENT_ID, config.AUTHORITY)
    params.set_redirect_uri(_BROKER_REDIRECT_URI)
    params.set_requested_scopes(list(config.SCOPES))
    if isinstance(renew_token, str) and renew_token:
        params.set_access_token_to_renew(renew_token)
    params.set_additional_parameter("msal_client_sku", _SKU)
    params.set_additional_parameter("msal_client_ver", _SKU_VER)
    return params


def _signin_silently():
    params = _auth_params()
    cb = pymsalruntime.CallbackData()
    pymsalruntime.signin_silently(
        params, _correlation_id(), lambda res, data=cb: data.complete(res)
    )
    if not cb.signal.wait(_SILENT_TIMEOUT_SEC):
        log.record("auth_timeout")
        return None
    return cb.result


def _read_account(account_id, corr_id):
    cb = pymsalruntime.CallbackData()
    pymsalruntime.read_account_by_id(
        account_id, corr_id, lambda res, data=cb: data.complete(res)
    )
    if not cb.signal.wait(_SILENT_TIMEOUT_SEC):
        log.record("auth_timeout")
        return None
    if cb.result is None or cb.result.get_error():
        return None
    return cb.result.get_account()


def _extract_username(account, result):
    if account is not None:
        name = account.get_user_name()
        if isinstance(name, str) and name.strip():
            return name
    raw_id_token = result.get_id_token()
    if isinstance(raw_id_token, str) and raw_id_token:
        try:
            claims = json.loads(raw_id_token)
        except ValueError:
            claims = None
        if isinstance(claims, dict):
            for key in ("preferred_username", "upn", "email", "name"):
                value = claims.get(key)
                if isinstance(value, str) and value.strip():
                    return value
    return None


def _correlation_id():
    """RFC 4122 UUIDv4 string using os.urandom (avoids importing uuid)."""
    raw = bytearray(os.urandom(16))
    raw[6] = (raw[6] & 0x0F) | 0x40
    raw[8] = (raw[8] & 0x3F) | 0x80
    h = raw.hex()
    return f"{h[0:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:32]}"

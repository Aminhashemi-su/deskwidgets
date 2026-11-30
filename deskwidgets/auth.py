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

# Network or broker hiccups (e.g. right after resume, before Wi-Fi is back). These must
# not sign the user out; the caller retries with backoff instead.
_TRANSIENT = frozenset((
    pymsalruntime.Response_Status.Status_NoNetwork,
    pymsalruntime.Response_Status.Status_NetworkTemporarilyUnavailable,
    pymsalruntime.Response_Status.Status_ServerTemporarilyUnavailable,
    pymsalruntime.Response_Status.Status_TransientError,
))


class Auth:
    def __init__(self, preferred_account_id=None):
        self._lock = threading.Lock()
        self._gen = 0
        self._account_id = None
        # Account chosen in an earlier run. Startup signs in with it instead of the
        # Windows default account, so a picked second account survives a restart.
        self._preferred = preferred_account_id if _is_id(preferred_account_id) else None
        # Accounts signed out this session. Hidden from accounts() even if the broker
        # sign-out could not run (offline), until the user picks them again.
        self._removed = set()
        self._username = None
        self._access_token = None
        self._access_until = 0.0
        self._pii_off = False
        self._transient = False

    def last_failure_transient(self):
        """True when the last token request failed for a temporary reason (worker thread)."""
        return self._transient

    def silent_token(self, force_refresh=False):
        self._transient = False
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
        if account is _UNAVAILABLE:
            self._transient = True
            return None
        if account is None:
            return None
        params = _auth_params(renew_token=stale_token)
        cb = pymsalruntime.CallbackData()
        pymsalruntime.acquire_token_silently(
            params, corr_id, account, lambda res, data=cb: data.complete(res)
        )
        if not cb.signal.wait(_SILENT_TIMEOUT_SEC):
            log.record("auth_timeout")
            self._transient = True
            return None
        return self._accept(cb.result, gen)

    def startup_token(self, hwnd):
        """Silent broker sign-in. Never opens a window.

        Uses the account remembered from the last run. If that account can't sign in
        silently, the card shows Sign in rather than quietly switching to the Windows
        default account. With no remembered account (first run) the default one is used.
        """
        del hwnd
        with self._lock:
            has_account = self._account_id is not None
            preferred = self._preferred
            self._preferred = None  # only the first startup sign-in uses it
            if not has_account and preferred:
                self._account_id = preferred
            gen = self._gen
        if has_account:
            return self.silent_token()
        if preferred:
            token = self.silent_token()
            if not token and not self._transient:
                with self._lock:
                    if gen == self._gen and self._account_id == preferred:
                        self._account_id = None
            return token
        self._transient = False
        self._ensure_pii_off()
        result = _signin_silently()
        return self._accept(result, gen)

    def interactive_token(self, hwnd):
        """Always opens the Windows account picker owned by hwnd.

        No silent attempt first: that signs straight back in with the Windows default
        account, so after Sign out the user could never choose a different account.
        """
        with self._lock:
            gen = self._gen
        self._transient = False
        self._ensure_pii_off()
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
        token = self._accept(cb.result, gen)
        if token:
            with self._lock:
                self._removed.discard(self._account_id)  # picked again: show it again
        return token

    def switch_to(self, account_id):
        """Make an account the broker already knows the active one (worker thread)."""
        if not _is_id(account_id):
            return None
        with self._lock:
            self._gen += 1
            self._account_id = account_id
            self._username = None
            self._access_token = None
            self._access_until = 0.0
        return self.silent_token()

    def account_id(self):
        """Broker id of the active account: a stable pseudonymous id, no name or email."""
        with self._lock:
            return self._account_id

    def accounts(self):
        """[(account_id, user_name)] the broker knows for this app (worker thread).

        The active account is always included. Names are for the menu only: never
        logged or stored. None when the broker could not answer (timeout, error): the
        caller keeps the list it has rather than hiding the other accounts.

        An account signed out this session stays hidden. If the broker still lists it
        (the sign-out ran offline), the broker sign-out is tried again.
        """
        self._ensure_pii_off()
        found = []
        retry_sign_out = []
        try:
            cb = pymsalruntime.CallbackData()
            pymsalruntime.discover_accounts(
                config.CLIENT_ID, _correlation_id(), lambda res, data=cb: data.complete(res)
            )
            if not cb.signal.wait(_SILENT_TIMEOUT_SEC):
                log.record("auth_timeout")
                return None
            if cb.result is None or cb.result.get_error():
                return None
            for account in cb.result.get_accounts() or ():
                account_id = account.get_account_id()
                if not _is_id(account_id) or any(a == account_id for a, _n in found):
                    continue
                if account_id in self._removed:
                    retry_sign_out.append(account)
                    continue
                found.append((account_id, _clean_name(account.get_user_name())))
        except Exception as exc:
            log.record(type(exc).__name__)
            return None
        for account in retry_sign_out:
            _broker_sign_out(account, _correlation_id())
        with self._lock:
            active, name = self._account_id, _clean_name(self._username)
        if active:
            if not any(a == active for a, _n in found):
                found.insert(0, (active, name))
            elif name:
                found = [(a, n or name) if a == active else (a, n) for a, n in found]
        return found

    def account_name(self):
        """Menu label only. Callers must not log or store it."""
        with self._lock:
            name = self._username
        return _clean_name(name)

    def sign_out(self, account_id):
        """Sign out account_id silently in the Windows broker.

        Always names the account: the in-memory session is dropped only when it belongs
        to that account, so a Sign out queued behind a switch never signs out the account
        being switched to.
        """
        if not _is_id(account_id):
            return
        with self._lock:
            if account_id == self._account_id:
                self._gen += 1
                self._account_id = None
                self._username = None
                self._access_token = None
                self._access_until = 0.0
            self._removed.add(account_id)
        try:
            self._ensure_pii_off()
            corr_id = _correlation_id()
            account = _read_account(account_id, corr_id)
            if account is None or account is _UNAVAILABLE:
                return  # offline: accounts() retries once the broker lists it again
            _broker_sign_out(account, corr_id)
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
        if result is None:
            # Only a broker timeout gets here (_signin_silently, interactive wait).
            self._transient = True
            return None
        error = result.get_error()
        if error:
            try:
                self._transient = error.get_status() in _TRANSIENT
            except Exception:
                self._transient = False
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
            if account_id and account_id != self._account_id:
                self._username = None  # never show the previous account's name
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


# _read_account result when the broker could not answer right now (timeout, no network):
# the account may be fine, so the caller must not sign the user out.
_UNAVAILABLE = object()


def _read_account(account_id, corr_id):
    cb = pymsalruntime.CallbackData()
    pymsalruntime.read_account_by_id(
        account_id, corr_id, lambda res, data=cb: data.complete(res)
    )
    if not cb.signal.wait(_SILENT_TIMEOUT_SEC):
        log.record("auth_timeout")
        return _UNAVAILABLE
    if cb.result is None:
        return None
    error = cb.result.get_error()
    if error:
        try:
            if error.get_status() in _TRANSIENT:
                return _UNAVAILABLE
        except Exception:
            pass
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


def _broker_sign_out(account, corr_id):
    try:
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


def _is_id(value):
    return isinstance(value, str) and bool(value.strip())


def _clean_name(name):
    if not isinstance(name, str):
        return None
    cleaned = " ".join(name.split())
    return cleaned[:80] if cleaned else None


def _correlation_id():
    """RFC 4122 UUIDv4 string using os.urandom (avoids importing uuid)."""
    raw = bytearray(os.urandom(16))
    raw[6] = (raw[6] & 0x0F) | 0x40
    raw[8] = (raw[8] & 0x3F) | 0x80
    h = raw.hex()
    return f"{h[0:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:32]}"

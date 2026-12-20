"""Angel One SmartAPI REST session: TOTP login, token refresh, logout, profile, per-endpoint rate limiting,
error capture for the diagnostics screen. Secrets and tokens are never logged or returned to the browser.

Endpoints and limits verified against https://smartapi.angelone.in/docs (RateLimit page, 2026-11-25).
The same client code is also used by market-lab, so our limits sit below the documented ones."""
import base64
import collections
import datetime as dt
import hashlib
import hmac
import json
import struct
import threading
import time
import urllib.error
import urllib.request

from ..base import ProviderError

BASE = "https://apiconnect.angelone.in"
P_LOGIN = "/rest/auth/angelbroking/user/v1/loginByPassword"
P_REFRESH = "/rest/auth/angelbroking/jwt/v1/generateTokens"
P_PROFILE = "/rest/secure/angelbroking/user/v1/getProfile"
P_LOGOUT = "/rest/secure/angelbroking/user/v1/logout"
P_RMS = "/rest/secure/angelbroking/user/v1/getRMS"
P_CANDLES = "/rest/secure/angelbroking/historical/v1/getCandleData"
P_OI = "/rest/secure/angelbroking/historical/v1/getOIData"
P_QUOTE = "/rest/secure/angelbroking/market/v1/quote/"
P_GREEKS = "/rest/secure/angelbroking/marketData/v1/optionGreek"
P_GAINERS = "/rest/secure/angelbroking/marketData/v1/gainersLosers"
P_PCR = "/rest/secure/angelbroking/marketData/v1/putCallRatio"
P_ORDERBOOK = "/rest/secure/angelbroking/order/v1/getOrderBook"
P_TRADEBOOK = "/rest/secure/angelbroking/order/v1/getTradeBook"
P_POSITIONS = "/rest/secure/angelbroking/order/v1/getPosition"
P_HOLDINGS = "/rest/secure/angelbroking/portfolio/v1/getAllHolding"
P_PLACE = "/rest/secure/angelbroking/order/v1/placeOrder"
P_MODIFY = "/rest/secure/angelbroking/order/v1/modifyOrder"
P_CANCEL = "/rest/secure/angelbroking/order/v1/cancelOrder"
P_ORDER_DETAILS = "/rest/secure/angelbroking/order/v1/details/"
P_GTT_LIST = "/rest/secure/angelbroking/gtt/v1/ruleList"

# (per second, per minute) — documented limits are higher; see module docstring.
LIMITS = {
    P_LOGIN: (1, 10), P_REFRESH: (1, 10), P_PROFILE: (2, 60), P_LOGOUT: (1, 10), P_RMS: (1, 30),
    P_CANDLES: (1, 30), P_OI: (1, 30), P_QUOTE: (3, 300), P_GREEKS: (1, 30), P_GAINERS: (1, 30), P_PCR: (1, 30),
    P_ORDERBOOK: (1, 30), P_TRADEBOOK: (1, 30), P_POSITIONS: (1, 30), P_HOLDINGS: (1, 30),
    P_PLACE: (5, 100), P_MODIFY: (5, 100), P_CANCEL: (5, 100), P_GTT_LIST: (2, 60), P_ORDER_DETAILS: (2, 100),
}

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


def totp(secret, at=None):
    sec = secret.replace(" ", "").upper()
    key = base64.b32decode(sec + "=" * (-len(sec) % 8))
    h = hmac.new(key, struct.pack(">Q", int(at or time.time()) // 30), hashlib.sha1).digest()
    o = h[-1] & 15
    return str((struct.unpack(">I", h[o:o + 4])[0] & 0x7fffffff) % 1000000).zfill(6)


class RateLimiter:
    """Sliding-window limiter per endpoint; callers block until a slot is free (or time out)."""

    def __init__(self):
        self.hits = collections.defaultdict(collections.deque)
        self.lock = threading.Lock()
        self.waits = collections.Counter()
        self.cool = {}                       # path -> time until which calls pause (after a 403 rate refusal)

    def penalize(self, path, seconds):
        with self.lock:
            self.cool[path] = max(self.cool.get(path, 0), time.time() + seconds)

    def acquire(self, path, timeout=90):
        ps, pm = LIMITS.get(path, (2, 60))
        end = time.time() + timeout
        while True:
            with self.lock:
                now = time.time()
                if self.cool.get(path, 0) > now:
                    self.waits[path] += 1
                    if now > end:
                        raise ProviderError("local rate limit wait timed out", "RATE_LOCAL", 429)
                    wait_cool = True
                else:
                    wait_cool = False
            if wait_cool:
                time.sleep(0.5)
                continue
            with self.lock:
                now = time.time()
                dq = self.hits[path]
                while dq and now - dq[0] > 60:
                    dq.popleft()
                last_sec = sum(1 for x in dq if now - x < 1)
                if last_sec < ps and len(dq) < pm:
                    dq.append(now)
                    return
                self.waits[path] += 1
            if time.time() > end:
                raise ProviderError("local rate limit wait timed out", "RATE_LOCAL", 429)
            time.sleep(0.15)

    def usage(self):
        now = time.time()
        with self.lock:
            return {p: {"last_min": sum(1 for x in dq if now - x <= 60), "limit_min": LIMITS.get(p, (2, 60))[1],
                        "waits": self.waits.get(p, 0), "paused_s": max(0, round(self.cool.get(p, 0) - now, 1))} for p, dq in self.hits.items()}


class AngelSession:
    """One logged-in SmartAPI session for one Angel One account (platform or a user's own)."""

    def __init__(self, creds, label="platform"):
        self._creds = {k: str(v).strip() for k, v in creds.items()}
        self.label = label
        self.jwt = self.refresh = self.feed = None
        self.login_at = None
        self.lock = threading.RLock()
        self.limiter = RateLimiter()
        self.errors = collections.deque(maxlen=100)
        self.calls = collections.Counter()
        self.last_ok = {}
        self.state = "logged out"

    # ---------- headers / transport ----------
    def _headers(self, auth=True):
        h = {"Content-Type": "application/json", "Accept": "application/json", "X-UserType": "USER",
             "X-SourceID": "WEB", "X-ClientLocalIP": "127.0.0.1", "X-ClientPublicIP": "127.0.0.1",
             "X-MACAddress": "00:00:00:00:00:00", "X-PrivateKey": self._creds["api_key"]}
        if auth and self.jwt:
            h["Authorization"] = "Bearer " + self.jwt
        return h

    def _raw(self, method, path, body=None, auth=True, timeout=30):
        self.limiter.acquire(path)
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(BASE + path, data=data, method=method, headers=self._headers(auth))
        self.calls[path] += 1
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                txt = r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            txt = e.read().decode("utf-8", "replace")[:300]
            self._err(path, f"HTTP {e.code}", txt)
            if e.code == 403 and "rate" in txt.lower():
                self.limiter.penalize(path, 3)       # Angel throttled: brief pause on this endpoint instead of hammering it
                raise ProviderError("Angel One rate limit (403)", "RATE", 429)
            if e.code in (401, 403):
                raise ProviderError(f"Angel One rejected the request (HTTP {e.code})", "AUTH", 401)
            raise ProviderError(f"Angel One HTTP {e.code}", "HTTP", 502)
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            self._err(path, "NETWORK", str(e)[:200])
            raise ProviderError(f"network error contacting Angel One: {str(e)[:120]}", "NET", 503)
        try:
            j = json.loads(txt)
        except ValueError:
            self._err(path, "BADJSON", txt[:200])
            if "exceeding access rate" in txt.lower() or "rate" in txt.lower():
                raise ProviderError("Angel One rate limit", "RATE", 429)
            raise ProviderError("Angel One returned a non-JSON response", "BADJSON", 502)
        return j

    def _err(self, path, code, msg):
        self.errors.append({"ts": time.time(), "path": path, "code": code, "message": _scrub(msg)})

    def call(self, method, path, body=None, retry_auth=True):
        """Authenticated call; logs in when needed and retries once after re-login on token errors."""
        with self.lock:
            if not self.jwt or self._expired():
                self.login()
        j = self._raw(method, path, body)
        ok = j.get("status") is True or j.get("success") is True
        if not ok:
            code = str(j.get("errorcode") or j.get("errorCode") or "")
            msg = str(j.get("message") or "")
            self._err(path, code or "FAIL", msg)
            if retry_auth and (code in ("AG8001", "AG8002", "AG8003", "AB8050", "AB8051", "AB1010")
                               or "token" in msg.lower()):
                with self.lock:
                    self.login()
                return self.call(method, path, body, retry_auth=False)
            raise ProviderError(f"Angel One: {msg or 'request failed'} {code}".strip(), code or "FAIL", 502)
        self.last_ok[path] = time.time()
        return j.get("data")

    # ---------- auth ----------
    def _expired(self):
        # SmartAPI sessions end at midnight IST; log in again on a new trading day.
        return self.login_at is None or dt.datetime.fromtimestamp(self.login_at, IST).date() != dt.datetime.now(IST).date()

    def login(self):
        with self.lock:
            body = {"clientcode": self._creds["client_code"], "password": self._creds["mpin"],
                    "totp": totp(self._creds["totp_secret"])}
            try:
                j = self._raw("POST", P_LOGIN, body, auth=False)
            except ProviderError as e:
                self.state = f"login failed: {e}"
                raise
            d = j.get("data") or {}
            if not j.get("status") or not d.get("jwtToken"):
                self.state = "login refused"
                self._err(P_LOGIN, str(j.get("errorcode")), str(j.get("message")))
                raise ProviderError(f"Angel One login refused: {j.get('message')} {j.get('errorcode')}", "LOGIN", 401)
            self.jwt, self.refresh, self.feed = d["jwtToken"], d.get("refreshToken"), d.get("feedToken")
            if self.jwt.startswith("Bearer "):
                self.jwt = self.jwt[7:]
            self.login_at = time.time()
            self.state = "logged in"
            self.last_ok[P_LOGIN] = time.time()

    def refresh_tokens(self):
        with self.lock:
            if not self.refresh:
                return self.login()
            j = self._raw("POST", P_REFRESH, {"refreshToken": self.refresh})
            d = j.get("data") or {}
            if not j.get("status") or not d.get("jwtToken"):
                return self.login()
            self.jwt = d["jwtToken"].replace("Bearer ", "")
            self.refresh = d.get("refreshToken", self.refresh)
            self.feed = d.get("feedToken", self.feed)
            self.state = "logged in (refreshed)"

    def logout(self):
        with self.lock:
            if self.jwt:
                try:
                    self._raw("POST", P_LOGOUT, {"clientcode": self._creds["client_code"]})
                except ProviderError:
                    pass
            self.jwt = self.refresh = self.feed = None
            self.login_at = None
            self.state = "logged out"

    def ws_headers(self):
        with self.lock:
            if not self.jwt or self._expired():
                self.login()
            return {"Authorization": "Bearer " + self.jwt, "x-api-key": self._creds["api_key"],
                    "x-client-code": self._creds["client_code"], "x-feed-token": self.feed}

    def status(self):
        return {"label": self.label, "state": self.state, "login_at": self.login_at,
                "has_feed_token": bool(self.feed), "calls": dict(self.calls), "last_ok": self.last_ok,
                "rate": self.limiter.usage(), "errors": list(self.errors)[-25:],
                "client": _mask(self._creds.get("client_code", ""))}


def _mask(s):
    return s[:2] + "*" * max(0, len(s) - 4) + s[-2:] if len(s) > 4 else "****"


def _scrub(msg):
    """Drop anything that looks like a token from error text before it is stored."""
    import re
    return re.sub(r"eyJ[\w\-\.]{20,}", "<token>", str(msg))[:300]

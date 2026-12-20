"""OANDA v20 REST + pricing stream: real-time spot forex, XAU_USD and XAG_USD with history down to 5-second
candles. Each user pastes their OWN API token (a free practice account works); it is stored encrypted with the server
key (same Fernet key as the Angel One credentials) and is only ever used for that user's charts.

Prices: bid candles / bid ticks, like MetaTrader 5, so both primary sources draw the same price series.
Daily bars: aligned to 17:00 New York (the forex day), weekly bars to Monday, matching MT5 brokers on New York close.
Docs: https://developer.oanda.com/rest-live-v20/introduction/"""
import collections
import datetime as dt
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

from cryptography.fernet import Fernet

from .base import ProviderError

HOSTS = {"practice": ("https://api-fxpractice.oanda.com", "https://stream-fxpractice.oanda.com"),
         "live": ("https://api-fxtrade.oanda.com", "https://stream-fxtrade.oanda.com")}
TF = {"5s": "S5", "10s": "S10", "15s": "S15", "30s": "S30", "1m": "M1", "2m": "M2", "4m": "M4", "5m": "M5", "10m": "M10",
      "15m": "M15", "30m": "M30", "1H": "H1", "2H": "H2", "3H": "H3", "4H": "H4", "6H": "H6", "8H": "H8", "12H": "H12",
      "1D": "D", "1W": "W", "1M": "M"}
NY = ZoneInfo("America/New_York")
HOW_TO = ("Free OANDA token: open a free practice (demo) account at oanda.com, then My Account > Manage API Access > "
          "Generate. Paste the token here; it is stored encrypted and used only for your charts.")
_lock = threading.Lock()
_cache = {}                                    # uid -> {"token", "account", "env"} (decrypted, in memory only)


def instrument(canon):
    return f"{canon[:3]}_{canon[3:]}"


def canon_of(inst):
    return inst.replace("_", "")


def tz_offset(now=None):
    """Seconds to add to UTC so the forex day (17:00 New York) starts at a UTC midnight: 7200 in winter, 10800 in summer."""
    ny = dt.datetime.fromtimestamp(now or time.time(), NY).utcoffset().total_seconds()
    return int(25200 + ny)


# ------------------------------------------------------------------ token storage (per user, encrypted)
def _fernet():
    from .. import config
    return Fernet(config.APP_KEY)


def _table():
    from .. import db
    db.run("CREATE TABLE IF NOT EXISTS data_tokens (user_id INTEGER NOT NULL, provider TEXT NOT NULL, enc TEXT NOT NULL, "
           "account TEXT, env TEXT, created REAL, PRIMARY KEY(user_id, provider))")
    return db


def _req(env, path, token, timeout=20, stream=False):
    url = HOSTS[env][1 if stream else 0] + path
    r = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}", "Accept-Datetime-Format": "UNIX",
                                             "Content-Type": "application/json", "User-Agent": "mws-charts/1.0"})
    return urllib.request.urlopen(r, timeout=timeout)


def _json(env, path, token, timeout=20):
    try:
        with _req(env, path, token, timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read()).get("errorMessage") or e.reason
        except Exception:
            msg = e.reason
        raise ProviderError(f"OANDA: {msg}", "OANDA", 401 if e.code in (401, 403) else 502)
    except Exception as e:
        raise ProviderError(f"OANDA: {str(e)[:100]}", "NET", 503)


def validate(token):
    """Find which environment the token belongs to and its first account. Raises ProviderError when invalid."""
    token = (token or "").strip()
    if len(token) < 20:
        raise ProviderError("That does not look like an OANDA API token. " + HOW_TO, "OANDA", 400)
    last = None
    for env in ("practice", "live"):
        try:
            accts = _json(env, "/v3/accounts", token).get("accounts") or []
        except ProviderError as e:
            last = e
            continue
        if accts:
            return env, accts[0]["id"]
    raise ProviderError(f"OANDA rejected the token ({last})" if last else "No OANDA account found for this token", "OANDA", 400)


def save_token(uid, token):
    env, acct = validate(token)
    db = _table()
    enc = _fernet().encrypt(json.dumps({"token": token.strip()}).encode()).decode()
    db.run("INSERT INTO data_tokens(user_id,provider,enc,account,env,created) VALUES (?,?,?,?,?,?) "
           "ON CONFLICT(user_id,provider) DO UPDATE SET enc=excluded.enc, account=excluded.account, env=excluded.env, created=excluded.created",
           (uid, "oanda", enc, acct, env, time.time()))
    with _lock:
        _cache[uid] = {"token": token.strip(), "account": acct, "env": env}
    db.audit(uid, "oanda_token_saved", {"env": env})
    return {"env": env, "account": acct}


def remove_token(uid):
    db = _table()
    db.run("DELETE FROM data_tokens WHERE user_id=? AND provider='oanda'", (uid,))
    with _lock:
        _cache.pop(uid, None)
    db.audit(uid, "oanda_token_removed", {})


def creds(uid):
    """{token, account, env} for this user, or None."""
    if uid is None:
        return None
    with _lock:
        if uid in _cache:
            return _cache[uid]
    try:
        row = _table().one("SELECT enc, account, env FROM data_tokens WHERE user_id=? AND provider='oanda'", (uid,))
    except Exception:
        return None
    c = None
    if row:
        c = {"token": json.loads(_fernet().decrypt(row["enc"].encode()))["token"], "account": row["account"], "env": row["env"]}
    with _lock:
        _cache[uid] = c
    return c


def status(uid):
    c = creds(uid)
    return {"connected": bool(c), "env": c and c["env"], "account": c and (c["account"][:4] + "…" + c["account"][-3:]), "how_to": HOW_TO}


# ------------------------------------------------------------------ history / quotes
def history(c, canon, tf, start=None, end=None):
    from .public import _base_tf, _secs, aggregate
    base, agg = _base_tf(tf, TF)
    sec = _secs(base)
    end = int(min(end or time.time(), time.time()))
    want = 2000 * (_secs(tf) // sec if agg else 1)
    start = int(start) if start else end - min(want, 5000) * sec
    bars, to = [], end
    for _ in range(8):                                    # newest first, 5000 candles per call
        q = {"granularity": TF[base], "price": "B", "to": to, "count": 5000, "dailyAlignment": 17,
             "alignmentTimezone": "America/New_York", "weeklyAlignment": "Monday"}
        rows = _json(c["env"], f"/v3/instruments/{instrument(canon)}/candles?" + urllib.parse.urlencode(q), c["token"]).get("candles") or []
        if not rows:
            break
        chunk = [[int(float(r["time"])), float(r["bid"]["o"]), float(r["bid"]["h"]), float(r["bid"]["l"]), float(r["bid"]["c"]), float(r.get("volume") or 0)]
                 for r in rows if "bid" in r]
        if not chunk:
            break
        bars = [b for b in chunk if b[0] >= start] + [b for b in bars if b[0] > chunk[-1][0]]
        if len(rows) < 5000 or chunk[0][0] <= start:
            break
        to = chunk[0][0] - 1
    bars.sort(key=lambda b: b[0])
    off = tz_offset()
    if agg:
        bars = [[b[0] - off] + b[1:] for b in aggregate([[b[0] + off] + b[1:] for b in bars], tf)]
    return {"bars": bars, "tf": tf, "native": base, "aggregated": agg, "from": bars[0][0] if bars else start, "to": end,
            "source": f"OANDA {c['env']} v20 · {instrument(canon)} spot bid prices, real time", "src": "oanda", "tz_offset": off}


def quotes(c, canons):
    if not canons:
        return {}
    q = urllib.parse.urlencode({"instruments": ",".join(instrument(x) for x in canons)})
    out = {}
    for p in _json(c["env"], f"/v3/accounts/{c['account']}/pricing?{q}", c["token"]).get("prices") or []:
        bid, ask = float(p["bids"][0]["price"]), float(p["asks"][0]["price"])
        out[canon_of(p["instrument"])] = {"ltp": bid, "bid": bid, "ask": ask, "t": float(p["time"]), "src": "oanda"}
    return out


# ------------------------------------------------------------------ live stream (one per user)
class OandaStream:
    """Pricing stream for one user's token. OANDA streams a fixed instrument list per connection, so a change of
    subscriptions reconnects (debounced). Emits bid as ltp, with bid/ask depth; batches 10x a second."""

    def __init__(self, uid, on_ticks=None, key_of=lambda canon: f"FX:{canon}"):
        self.uid, self.on_ticks, self.key_of = uid, on_ticks, key_of
        self.subs = {}
        self.last = {}
        self.lock = threading.RLock()
        self.running = False
        self._gen = 0
        self._resp = None
        self.status = {"state": "stopped", "connected_at": None, "ticks": 0, "dropped_dupe": 0, "dropped_old": 0, "last_tick_at": None,
                       "last_tick_key": None, "errors": collections.deque(maxlen=50), "reconnects": collections.deque(maxlen=50),
                       "failed_subs": collections.deque(maxlen=50), "last_pong": None, "bytes": 0}
        self._pending = set()

    def start(self):
        if self.running:
            return
        self.running = True
        threading.Thread(target=self._loop, daemon=True, name=f"oanda-{self.uid}").start()
        threading.Thread(target=self._flush, daemon=True).start()

    def stop(self):
        self.running = False
        self._kick()

    def _kick(self):
        self._gen += 1
        try:
            self._resp and self._resp.close()
        except Exception:
            pass

    def subscribe(self, keys, mode="QUOTE"):
        new = [k for k in keys if k not in self.subs]
        with self.lock:
            for k in keys:
                self.subs[k] = 2
        if new:
            self._kick()
        return keys

    def unsubscribe(self, keys):
        with self.lock:
            for k in keys:
                self.subs.pop(k, None)

    def snapshot(self, keys=None):
        with self.lock:
            return dict(self.last) if keys is None else {k: self.last[k] for k in keys if k in self.last}

    def health(self):
        s = dict(self.status)
        for k in ("errors", "reconnects", "failed_subs"):
            s[k] = list(s[k])[-20:]
        s["subscriptions"] = len(self.subs)
        s["stale"] = bool(self.status["last_tick_at"] and time.time() - self.status["last_tick_at"] > 120)
        return s

    def _flush(self):
        while self.running:
            time.sleep(0.1)
            with self.lock:
                keys, self._pending = self._pending, set()
                batch = {k: dict(self.last[k]) for k in keys if k in self.last}
            if batch and self.on_ticks:
                try:
                    self.on_ticks(batch)
                except Exception as e:
                    self.status["errors"].append({"ts": time.time(), "msg": f"listener: {str(e)[:100]}"})

    def _daystats(self, c, canons):
        """Today's open/high/low and the previous forex-day close (17:00 New York) for the change column."""
        for canon in canons:
            try:
                q = urllib.parse.urlencode({"granularity": "D", "price": "B", "count": 2, "dailyAlignment": 17, "alignmentTimezone": "America/New_York"})
                rows = _json(c["env"], f"/v3/instruments/{instrument(canon)}/candles?{q}", c["token"]).get("candles") or []
            except ProviderError:
                continue
            if len(rows) < 2:
                continue
            key, today, prev = self.key_of(canon), rows[-1]["bid"], rows[-2]["bid"]
            with self.lock:
                t = dict(self.last.get(key) or {"key": key})
                t.update(open=float(today["o"]), high=float(today["h"]), low=float(today["l"]), close=float(prev["c"]))
                if t.get("ltp"):
                    t["high"], t["low"] = max(t["high"], t["ltp"]), min(t["low"], t["ltp"])
                    self._pending.add(key)
                self.last[key] = t

    def _loop(self):
        wait = 1
        while self.running:
            c = creds(self.uid)
            with self.lock:
                canons = sorted({k.split(":", 1)[1] for k in self.subs})
            if not c or not canons:
                self.status["state"] = "no OANDA token" if not c else "idle"
                time.sleep(0.5)
                continue
            gen = self._gen
            started = time.time()
            try:
                q = urllib.parse.urlencode({"instruments": ",".join(instrument(x) for x in canons)})
                self._resp = _req(c["env"], f"/v3/accounts/{c['account']}/pricing/stream?{q}", c["token"], timeout=30, stream=True)
                self.status.update(state="live", connected_at=time.time())
                threading.Thread(target=self._daystats, args=(c, canons), daemon=True).start()
                for line in self._resp:
                    if not self.running or gen != self._gen:
                        break
                    self.status["bytes"] += len(line)
                    try:
                        m = json.loads(line)
                    except ValueError:
                        continue
                    if m.get("type") == "HEARTBEAT":
                        self.status["last_pong"] = time.time()
                        continue
                    if m.get("type") != "PRICE" or not m.get("bids"):
                        continue
                    key = self.key_of(canon_of(m["instrument"]))
                    bid, ask = float(m["bids"][0]["price"]), float(m["asks"][0]["price"])
                    tick = {"key": key, "ltp": bid, "bid": bid, "ask": ask, "t": float(m["time"]), "rx": time.time(), "src": "oanda",
                            "depth": {"buy": [{"price": bid, "qty": None, "orders": None}], "sell": [{"price": ask, "qty": None, "orders": None}]}}
                    with self.lock:
                        prev = self.last.get(key) or {}
                        for f in ("close", "open"):
                            if f in prev:
                                tick[f] = prev[f]
                        if "high" in prev:
                            tick["high"], tick["low"] = max(prev["high"], bid), min(prev["low"], bid)
                        self.last[key] = tick
                        self._pending.add(key)
                    self.status["ticks"] += 1
                    self.status["last_tick_at"] = time.time()
                    self.status["last_tick_key"] = key
                wait = 1
            except Exception as e:
                if self.running and gen == self._gen:
                    self.status["errors"].append({"ts": time.time(), "msg": str(e)[:160]})
            finally:
                try:
                    self._resp and self._resp.close()
                except Exception:
                    pass
            if not self.running:
                break
            if gen != self._gen:
                time.sleep(0.3)                           # subscription change: reconnect at once (debounced)
                continue
            self.status["state"] = "reconnecting"
            self.status["reconnects"].append({"ts": time.time(), "after_s": round(time.time() - started, 1)})
            time.sleep(wait)
            wait = min(wait * 2, 30)

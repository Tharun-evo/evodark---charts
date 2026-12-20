"""Historical candles from Angel One getCandleData, chunked by the documented max days per interval,
cached in SQLite. Past days are cached permanently; today's bars are always re-fetched (they are still forming).
No candle is ever synthesised: gaps stay gaps."""
import datetime as dt
import threading
import time

from ... import db
from ... import timeframes as TF
from ..base import ProviderError
from . import client as C
from . import instruments as I

IST = TF.IST
_locks = {}
_glock = threading.Lock()
STATS = {"requests": 0, "cache_hits": 0, "bars_fetched": 0, "last_ok": None, "last_error": None}


def _lock_for(k):
    with _glock:
        return _locks.setdefault(k, threading.Lock())


def _fmt(ts):
    return dt.datetime.fromtimestamp(ts, IST).strftime("%Y-%m-%d %H:%M")


def _parse_rows(rows):
    out = []
    for r in rows or []:
        try:
            t = int(dt.datetime.fromisoformat(r[0]).timestamp())
            o, h, l, c, v = (float(x) for x in r[1:6])
        except (ValueError, TypeError, IndexError):
            continue
        if not (h >= max(o, c) - 1e-9 and l <= min(o, c) + 1e-9 and l > 0):
            continue                                       # reject malformed bars (data validation)
        out.append([t, o, h, l, c, v])
    return out


def _covered(key, tf):
    return [(r["a"], r["b"]) for r in db.q("SELECT a,b FROM candle_cover WHERE key=? AND tf=? ORDER BY a", (key, tf))]


def _missing(cover, a, b):
    """Sub-ranges of [a,b] not inside any covered range."""
    gaps, cur = [], a
    for ca, cb in sorted(cover):
        if cb < cur:
            continue
        if ca > cur:
            gaps.append((cur, min(ca, b)))
        cur = max(cur, cb)
        if cur >= b:
            break
    if cur < b:
        gaps.append((cur, b))
    return [(x, y) for x, y in gaps if y - x > 60]


def _store(key, tf, bars, a, b, complete_until):
    c = db.conn()
    c.executemany("INSERT OR REPLACE INTO candles(key,tf,t,o,h,l,c,v) VALUES (?,?,?,?,?,?,?,?)",
                  [(key, tf, *x) for x in bars])
    if complete_until > a:
        c.execute("INSERT INTO candle_cover(key,tf,a,b,fetched) VALUES (?,?,?,?,?)", (key, tf, a, min(b, complete_until), time.time()))
        _merge_cover(c, key, tf)
    c.commit()


def _merge_cover(c, key, tf):
    rows = c.execute("SELECT a,b FROM candle_cover WHERE key=? AND tf=? ORDER BY a", (key, tf)).fetchall()
    merged = []
    for a, b in rows:
        if merged and a <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    c.execute("DELETE FROM candle_cover WHERE key=? AND tf=?", (key, tf))
    c.executemany("INSERT INTO candle_cover(key,tf,a,b,fetched) VALUES (?,?,?,?,?)", [(key, tf, a, b, time.time()) for a, b in merged])


_recent = {}      # (key, tf) -> time of last fetch that reached today; avoids duplicate calls within 20 s


def fetch_native(sess, key, tf, start, end):
    """Native-interval candles [start,end] (epoch s), using the cache and chunked API calls."""
    ins = I.get(key)
    if not ins:
        raise ProviderError(f"unknown instrument {key}", "NOINST", 404)
    interval = TF.NATIVE[tf]
    today0 = int(dt.datetime.now(IST).replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
    with _lock_for((key, tf)):
        gaps = _missing(_covered(key, tf), start, end)
        if gaps and gaps[-1][1] >= today0 and time.time() - _recent.get((key, tf), 0) < 20 and end - 120 <= _recent.get((key, tf, "end"), 0):
            gaps = [g for g in gaps if g[1] < today0]          # today's part was fetched seconds ago: serve from cache
        if any(g[1] >= today0 for g in gaps):
            _recent[(key, tf)] = time.time(); _recent[(key, tf, "end")] = end
        if not gaps:
            STATS["cache_hits"] += 1
        step = TF.MAX_DAYS[tf] * 86400 - 60
        for ga, gb in gaps:
            b = gb
            empties = 0
            while b > ga:
                a = max(ga, b - step)
                body = {"exchange": ins["exch"], "symboltoken": ins["token"], "interval": interval,
                        "fromdate": _fmt(a), "todate": _fmt(b)}
                STATS["requests"] += 1
                try:
                    rows = None
                    for attempt in range(8):        # Angel One 403 rate limit: back off and retry (shared client code)
                        try:
                            rows = sess.call("POST", C.P_CANDLES, body)
                            break
                        except ProviderError as e:
                            if e.code != "RATE" or attempt == 7:
                                raise
                            time.sleep(1 + attempt * 0.5)
                            STATS["rate_retries"] = STATS.get("rate_retries", 0) + 1
                            # the limiter now pauses this endpoint for 15 s; the next attempt waits for that
                except ProviderError as e:
                    STATS["last_error"] = {"ts": time.time(), "msg": str(e), "key": key, "tf": tf}
                    if str(e.code) in ("AB1004",) or "No Data" in str(e):  # "no data" for range
                        rows = []
                    else:
                        raise
                bars = _parse_rows(rows)
                STATS["bars_fetched"] += len(bars)
                STATS["last_ok"] = time.time()
                _store(key, tf, bars, a, b, complete_until=today0)
                empties = empties + 1 if not bars else 0
                if empties >= 2 and a < end - 400 * 86400:
                    # long run of empty chunks far in the past: before listing; mark covered and stop
                    _store(key, tf, [], ga, a, complete_until=today0)
                    break
                b = a - 60
    rows = db.q("SELECT t,o,h,l,c,v FROM candles WHERE key=? AND tf=? AND t>=? AND t<=? ORDER BY t", (key, tf, start, end))
    return [[r["t"], r["o"], r["h"], r["l"], r["c"], r["v"]] for r in rows]


def history(sess, key, tf, start=None, end=None):
    """Bars of any supported timeframe. Returns {bars, tf, native, aggregated, from, to}."""
    base, agg = TF.base_for(tf)
    if base is None:
        raise ProviderError("second-based bars are built from live ticks only; Angel One has no historical seconds data",
                            "NOSECONDS", 400)
    now = int(time.time())
    end = int(end or now)
    if start is None:
        days = TF.DEFAULT_DAYS.get(base, 365)
        n, u = TF.parse(tf)
        if u in "WM":
            days = 365 * 20
        elif u == "D" and n > 1:
            days = 365 * 10
        elif u == "H" and n > 1:
            days = 365 * 2
        start = end - days * 86400
    start = int(start)
    ins = I.get(key)
    bars = fetch_native(sess, key, base, start, end)
    if agg:
        bars = TF.aggregate(bars, tf, ins["exch"] if ins else "NSE")
    return {"bars": bars, "tf": tf, "native": base, "aggregated": agg, "from": start, "to": end}

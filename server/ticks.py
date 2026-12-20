"""Tick recorder: every live tick the server receives for a subscribed instrument (Angel One NSE/BSE/MCX, MT5,
Kraken / forex streams) is kept in data/ticks.db so seconds charts (1s..59s) and bar replay have real history since
recording began. Binance is skipped: it has real 1-second klines.

  * no timers of its own: Stream._on_message calls add(); the hub listener (called by the stream's 200 ms batch loop)
    calls on_batch(), which writes the buffer at most once a second in one transaction
  * compact schema: integer key id, exchange time in ms, price, cumulative volume; index (k, t)
  * retention: the latest MWS_TICK_RETENTION_DAYS trading days (days that have ticks; default 10)
  * nothing runs when the server is stopped (in-process only); the buffer is flushed at exit
"""
import atexit
import datetime as dt
import math
import os
import sqlite3
import threading
import time

from . import config

ENABLED = os.environ.get("MWS_TICK_RECORD", "1") == "1"
RETENTION_DAYS = max(1, int(os.environ.get("MWS_TICK_RETENTION_DAYS", "10")))
PATH = config.DATA / "ticks.db"
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
SKIP_EXCH = ("BINANCE",)          # real 1-second history exists
MAX_BARS = 20000

SCHEMA = """
CREATE TABLE IF NOT EXISTS tick_keys(id INTEGER PRIMARY KEY, key TEXT UNIQUE NOT NULL, first_t INTEGER);
CREATE TABLE IF NOT EXISTS ticks(k INTEGER NOT NULL, t INTEGER NOT NULL, p REAL NOT NULL, v REAL);
CREATE INDEX IF NOT EXISTS ticks_kt ON ticks(k, t);
CREATE TABLE IF NOT EXISTS tick_days(day TEXT PRIMARY KEY);
"""

_buf = []                         # (key, t_ms, price, vol)
_blk = threading.Lock()           # buffer
_wlk = threading.Lock()           # writer
_last = {}                        # key -> (t_ms, price, vol) last buffered (dedupe of batch-fed streams)
_ids = {}
STATE = {"last_write": 0.0, "last_prune": 0.0, "written": 0, "errors": 0, "last_error": None}
_db = {"conn": None}


def _conn():
    c = _db["conn"]
    if c is None:
        c = sqlite3.connect(str(PATH), check_same_thread=False, timeout=5)
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA synchronous=NORMAL")
        c.executescript(SCHEMA)
        _db["conn"] = c
    return c


def _reader():
    c = sqlite3.connect(str(PATH), timeout=5)
    c.executescript(SCHEMA)
    return c


def recordable(key):
    return ENABLED and isinstance(key, str) and ":" in key and not key.startswith(SKIP_EXCH)


def add(key, t, price, vol=None, rx=None):
    """Buffer one tick (t = exchange time, seconds). Stale snapshots (exchange time far from receive time) are skipped."""
    if not recordable(key) or price is None or not t:
        return
    try:
        t, price = float(t), float(price)
    except (TypeError, ValueError):
        return
    if not (math.isfinite(t) and math.isfinite(price)) or price <= 0:
        return
    if abs((rx or time.time()) - t) > 180:
        return
    tm = int(round(t * 1000))
    v = float(vol) if vol is not None else None
    with _blk:
        prev = _last.get(key)
        if prev and prev == (tm, price, v):
            return
        _last[key] = (tm, price, v)
        _buf.append((key, tm, price, v))


def on_batch(sid, batch):
    """Hub listener. Angel One streams already add every packet in Stream._on_message; other streams (MT5, Kraken,
    forex) are fed from their batches here. Then write if a second has passed since the last write."""
    if not ENABLED:
        return
    if sid.startswith("public:") or sid == "mt5":
        for k, x in batch.items():
            if x.get("ltp") is not None and x.get("t"):
                add(k, x["t"], x["ltp"], x.get("cvol", x.get("vol")), x.get("rx"))
    flush_if_due()


def flush_if_due(now=None):
    now = now or time.time()
    if now - STATE["last_write"] >= 1.0:
        flush(now)


def _kid(c, key, t_ms):
    i = _ids.get(key)
    if i is None:
        c.execute("INSERT OR IGNORE INTO tick_keys(key, first_t) VALUES (?, ?)", (key, t_ms))
        i = c.execute("SELECT id FROM tick_keys WHERE key=?", (key,)).fetchone()[0]
        _ids[key] = i
    return i


def flush(now=None):
    now = now or time.time()
    with _blk:
        rows, _buf[:] = list(_buf), []
    STATE["last_write"] = now
    if not rows:
        return 0
    with _wlk:
        try:
            c = _conn()
            with c:
                out = [(_kid(c, k, t), t, p, v) for k, t, p, v in rows]
                c.executemany("INSERT INTO ticks(k, t, p, v) VALUES (?,?,?,?)", out)
                days = {dt.datetime.fromtimestamp(t / 1000, IST).strftime("%Y-%m-%d") for _, t, _, _ in rows}
                c.executemany("INSERT OR IGNORE INTO tick_days(day) VALUES (?)", [(d,) for d in days])
            STATE["written"] += len(out)
            if now - STATE["last_prune"] > 600:
                STATE["last_prune"] = now
                prune(c)
        except Exception as e:                      # never break the feed because of the recorder
            STATE["errors"] += 1
            STATE["last_error"] = str(e)[:200]
            return 0
    return len(rows)


def prune(c=None, keep=None):
    """Keep the latest `keep` trading days (days that have any recorded tick)."""
    c = c or _conn()
    keep = keep or RETENTION_DAYS
    days = [r[0] for r in c.execute("SELECT day FROM tick_days ORDER BY day DESC")]
    if len(days) <= keep:
        return 0
    cut_day = days[keep - 1]
    y, m, d = map(int, cut_day.split("-"))
    cut_ms = int(dt.datetime(y, m, d, tzinfo=IST).timestamp() * 1000)
    with c:
        n = c.execute("DELETE FROM ticks WHERE t < ?", (cut_ms,)).rowcount
        c.execute("DELETE FROM tick_days WHERE day < ?", (cut_day,))
        c.execute("UPDATE tick_keys SET first_t = (SELECT MIN(t) FROM ticks WHERE ticks.k = tick_keys.id)")
    return n


def info(key):
    """{since, last, count} for one key (seconds), or since None when nothing is recorded."""
    flush()
    if not PATH.exists():
        return {"key": key, "since": None, "last": None, "retention_days": RETENTION_DAYS, "enabled": ENABLED}
    c = _reader()
    try:
        r = c.execute("SELECT id, first_t FROM tick_keys WHERE key=?", (key,)).fetchone()
        last = c.execute("SELECT MAX(t) FROM ticks WHERE k=?", (r[0],)).fetchone()[0] if r else None
        return {"key": key, "since": r[1] / 1000 if r and r[1] else None, "last": last / 1000 if last else None,
                "retention_days": RETENTION_DAYS, "enabled": ENABLED}
    finally:
        c.close()


def bars_from_ticks(rows, n):
    """rows: (t_ms, price, cumulative volume) ascending -> [[t, o, h, l, c, v]] of n-second buckets (t = floor(t/n)*n,
    the same bucketing as the browser). Volume = increase of the cumulative counter (a counter reset adds nothing)."""
    out, cur, pv = [], None, None
    for t_ms, p, v in rows:
        t = t_ms / 1000.0
        b = int(t // n * n)
        dv = 0
        if v is not None:
            if pv is not None and v >= pv:
                dv = v - pv
            pv = v
        if cur and cur[0] == b:
            if p > cur[2]:
                cur[2] = p
            if p < cur[3]:
                cur[3] = p
            cur[4] = p
            cur[5] += dv
        else:
            if cur:
                out.append(cur)
            cur = [b, p, p, p, p, dv]
    if cur:
        out.append(cur)
    return out


def _fmt(t):
    return dt.datetime.fromtimestamp(t, IST).strftime("%d %b %Y %H:%M IST")


def history(key, n, start=None, end=None, limit=MAX_BARS):
    """n-second bars for key from recorded ticks. Without start: the latest ~1500+ bars (widening back over gaps)."""
    flush()
    end = float(end or time.time())
    inf = info(key)
    since = inf["since"]
    note = (f"Seconds history recorded from live ticks since {_fmt(since)}" if since else
            "Seconds bars built from live ticks; recording starts now (no recorded history yet)")
    res = {"bars": [], "tf": f"{n}s", "native": "recorded ticks", "aggregated": True, "from": start, "to": end,
           "source": note, "recorded_since": since, "retention_days": RETENTION_DAYS}
    if not since or end < since:
        return res
    c = _reader()
    try:
        kid = c.execute("SELECT id FROM tick_keys WHERE key=?", (key,)).fetchone()[0]

        def rows(a, b):
            return c.execute("SELECT t, p, v FROM ticks WHERE k=? AND t>=? AND t<=? ORDER BY t", (kid, int(a * 1000), int(b * 1000))).fetchall()
        if start is not None:
            a = max(float(start), since)
            # extend back one bucket so the first bar's volume delta has a previous counter value
            bars = bars_from_ticks(rows(a - n, end), n)
            bars = [b for b in bars if float(start) <= b[0] <= end]
        else:
            span = max(n * 2000, 1800)
            while True:
                a = max(end - span, since)
                bars = bars_from_ticks(rows(a, end), n)
                if len(bars) >= 1500 or a <= since:
                    break
                span *= 4
        if len(bars) > limit:
            bars = bars[-limit:]
        res["bars"] = bars
        res["from"] = bars[0][0] if bars else start
        return res
    finally:
        c.close()


def health():
    with _blk:
        pending = len(_buf)
    return {**STATE, "enabled": ENABLED, "pending": pending, "retention_days": RETENTION_DAYS, "path": str(PATH)}


atexit.register(lambda: flush())

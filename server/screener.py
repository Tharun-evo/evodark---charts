"""Screener over an index universe. Live columns come from batched Angel One FULL quotes (50 per call).
Technical conditions run on cached daily candles plus today's bar from the quote (built from today's real
open/high/low/LTP/volume, labelled 'forming'). Daily history is fetched once per symbol and then cached;
a background warm-up respects the historical API rate limit (about 30 calls a minute)."""
import datetime as dt
import threading
import time

import numpy as np

from . import ta, universe
from .providers.angel import history as H

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
WARM = {"running": False, "done": 0, "total": 0, "universe": None, "errors": 0, "started": None}
_qcache = {}


def _today0():
    return int(dt.datetime.now(IST).replace(hour=0, minute=0, second=0, microsecond=0).timestamp())


def traded_today(q):
    """True only if the quote's last trade happened today (IST). Angel's feed time is stamped even when the
    market is shut, so the exchange TRADE time is used; without it, no forming bar is added."""
    tt = q.get("trade_time")
    try:
        d = dt.datetime.strptime(tt, "%d-%b-%Y %H:%M:%S").date()
    except (TypeError, ValueError):
        return False
    return d == dt.datetime.now(IST).date()


def daily_cached(prov, key, days=400):
    """Past daily bars (complete days only, served from cache after the first fetch)."""
    end = _today0() - 1
    if not hasattr(prov, "sess"):                      # free data (no Angel One session)
        return [b for b in prov.history(key, "1D", end - days * 86400, end)["bars"] if b[0] <= end]
    return H.fetch_native(prov.sess, key, "1D", end - days * 86400, end)


def warm(prov, uni):
    if WARM["running"]:
        return WARM
    mem = universe.members(uni)
    WARM.update(running=True, done=0, total=len(mem), universe=uni, errors=0, started=time.time())

    def run():
        for m in mem:
            try:
                daily_cached(prov, m["key"])
            except Exception:
                WARM["errors"] += 1
            WARM["done"] += 1
        WARM["running"] = False

    threading.Thread(target=run, daemon=True, name="screener-warm").start()
    return WARM


def quotes(prov, keys, ttl=15):
    now = time.time()
    need = [k for k in keys if k not in _qcache or now - _qcache[k][0] > ttl]
    if need:
        for k, v in prov.quotes(need, "FULL").items():
            _qcache[k] = (now, v)
    return {k: _qcache[k][1] for k in keys if k in _qcache}


QUOTE_FIELDS = {"ltp", "chgp", "vol", "h52", "l52", "from_h52", "from_l52", "turnover", "gap", "range_pct", "oi"}


def _qfield(q, f):
    if f == "from_h52":
        return (q["ltp"] / q["h52"] - 1) * 100 if q.get("h52") and q.get("ltp") else None
    if f == "from_l52":
        return (q["ltp"] / q["l52"] - 1) * 100 if q.get("l52") and q.get("ltp") else None
    if f == "turnover":
        return (q.get("vol") or 0) * (q.get("atp") or q.get("ltp") or 0) / 1e7      # crore
    if f == "gap":
        return (q["open"] / q["close"] - 1) * 100 if q.get("open") and q.get("close") else None
    if f == "range_pct":
        return (q["high"] - q["low"]) / q["close"] * 100 if q.get("close") and q.get("high") else None
    return q.get(f)


def _cmp(a, op, b):
    if a is None:
        return False
    return {">": a > b, "<": a < b, ">=": a >= b, "<=": a <= b, "=": a == b}[op]


def run(prov, uni, quote_filters=None, rule=None, logic="all", limit=500):
    mem = universe.members(uni)
    keys = [m["key"] for m in mem]
    qs = quotes(prov, keys)
    out, no_hist = [], 0
    for m in mem:
        q = qs.get(m["key"]) or {}
        if q.get("error") or q.get("ltp") is None:
            continue
        row = {"symbol": m["symbol"], "name": m.get("name"), "industry": m.get("industry"), "key": m["key"],
               "ltp": q.get("ltp"), "chgp": q.get("chgp"), "vol": q.get("vol"), "h52": q.get("h52"), "l52": q.get("l52"),
               "from_h52": _qfield(q, "from_h52"), "turnover": _qfield(q, "turnover"), "gap": _qfield(q, "gap"),
               "uc": q.get("uc"), "lc": q.get("lc")}
        checks = [_cmp(_qfield(q, f["field"]), f["op"], float(f["value"])) for f in (quote_filters or [])]
        tech = None
        if rule:
            bars = _cached_only(prov, m["key"])
            if not bars:
                no_hist += 1
                checks.append(False)
            else:
                if q.get("open") and q.get("high") and traded_today(q):
                    bars = bars + [[_today0(), q["open"], q["high"], q["low"], q["ltp"], q.get("vol") or 0]]
                sig = ta.eval_cond(rule, bars)
                tech = bool(sig[-1])
                checks.append(tech)
                c = np.array([b[4] for b in bars])
                r = ta.rsi(c, 14)
                row["rsi14"] = None if np.isnan(r[-1]) else round(float(r[-1]), 1)
        ok = (all(checks) if logic == "all" else any(checks)) if checks else True
        if ok:
            out.append(row)
    out.sort(key=lambda r: -(r["chgp"] or 0))
    return {"universe": uni, "count": len(out), "scanned": len(mem), "rows": out[:limit], "missing_history": no_hist,
            "warm": WARM, "asof": time.time(), "note": "Technical rules use cached daily bars plus today's bar only if the symbol traded today (forming during market hours)."}


def _cached_only(prov, key):
    """Use cached daily history only (no API call inside a scan); the warm-up fills the cache."""
    from . import db
    end = _today0() - 1
    rows = db.q("SELECT t,o,h,l,c,v FROM candles WHERE key=? AND tf='1D' AND t>=? AND t<=? ORDER BY t", (key, end - 400 * 86400, end))
    return [[r["t"], r["o"], r["h"], r["l"], r["c"], r["v"]] for r in rows]

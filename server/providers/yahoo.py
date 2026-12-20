"""Yahoo Finance chart API: the no-key fallback for forex and metals history (used only when neither the owner's MT5
feed nor an OANDA token is available). Delayed / snapshot data, so it is always labelled as such.

Quality gate: Yahoo's intraday forex bars below 15 minutes are often quote snapshots (high == low == close) rather
than real candles; EURUSD=X / GBPUSD=X / AUDUSD=X 1-minute bars were 100% flat when audited (Nov 2026). Any request
whose bars are mostly flat is refused with a clear message instead of drawing a wrong chart.
Gold and silver: Yahoo has no spot XAUUSD=X / XAGUSD=X (404), so COMEX futures GC=F / SI=F are used and labelled
"COMEX futures, not spot" (futures trade a few dollars above spot)."""
import json
import time
import urllib.parse
import urllib.request

from .base import ProviderError

UA = {"User-Agent": "Mozilla/5.0 (mws-charts)"}
METALS = {"XAUUSD": ("GC=F", "COMEX gold futures (GC=F), not spot"), "XAGUSD": ("SI=F", "COMEX silver futures (SI=F), not spot")}
TF = {"1m": "1m", "2m": "2m", "5m": "5m", "15m": "15m", "30m": "30m", "1H": "60m", "1D": "1d", "1W": "1wk", "1M": "1mo"}
MAX_DAYS = {"1m": 7, "2m": 59, "5m": 59, "15m": 59, "30m": 59, "60m": 729}      # Yahoo's look-back limits per interval
FLAT_LIMIT = 0.10          # more than 10% of bars with high == low: not real candles


def ticker(canon):
    return METALS[canon][0] if canon in METALS else f"{canon}=X"


def label(canon):
    what = METALS[canon][1] if canon in METALS else f"{canon}=X"
    return f"Yahoo Finance {what} · delayed, no key"


def _get(url, timeout=20):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return json.loads(r.read())


def chart(sym, interval, start=None, end=None):
    end = int(end or time.time())
    days = MAX_DAYS.get(interval)
    if start is None:
        span = {"1m": 5, "2m": 20, "5m": 30, "15m": 59, "30m": 59, "60m": 365}.get(interval, 365 * 20) * 86400
        start = end - span
    if days:
        start = max(int(start), int(time.time()) - days * 86400 + 60)
    q = urllib.parse.urlencode({"interval": interval, "period1": int(start), "period2": end, "includePrePost": "true"})
    try:
        j = _get(f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?{q}")
    except Exception as e:
        raise ProviderError(f"Yahoo Finance {sym}: {str(e)[:100]}", "NET", 503)
    res = (j.get("chart") or {}).get("result") or []
    if not res:
        raise ProviderError(f"Yahoo Finance has no data for {sym}", "NODATA", 404)
    r = res[0]
    q0 = (r.get("indicators") or {}).get("quote", [{}])[0]
    bars = []
    for i, t in enumerate(r.get("timestamp") or []):
        o, h, lo, c = (q0.get(k, [None])[i] for k in ("open", "high", "low", "close"))
        if None in (o, h, lo, c):
            continue
        bars.append([int(t), float(o), float(max(h, o, c)), float(min(lo, o, c)), float(c), float(q0.get("volume", [0])[i] or 0)])
    return bars, r.get("meta") or {}


def flat_share(bars):
    if not bars:
        return 0.0
    return sum(1 for b in bars if b[2] == b[3]) / len(bars)


def _fill_last_day(sym, bars, meta):
    """Yahoo's daily bars for NSE/BSE often lag the latest session by a day. When the last trade is newer than the last
    daily bar, build the missing day(s) from 15-minute bars so the chart and the change % stay correct."""
    t = meta.get("regularMarketTime")
    off = int(meta.get("gmtoffset") or 0)
    if not t or not bars:
        return bars
    day = lambda x: int((x + off) // 86400)
    last = day(bars[-1][0])
    if day(t) <= last:
        return bars
    try:
        intra, _ = chart(sym, "15m", (last + 1) * 86400 - off)
    except ProviderError:
        return bars
    days = {}
    for b in intra:
        d = day(b[0])
        if d <= last:
            continue
        if d not in days:
            days[d] = [b[0], b[1], b[2], b[3], b[4], b[5]]
        else:
            x = days[d]; x[2] = max(x[2], b[2]); x[3] = min(x[3], b[3]); x[4] = b[4]; x[5] += b[5]
    for d in sorted(days):
        x = days[d]
        if d == day(t) and meta.get("regularMarketPrice"):
            p = float(meta["regularMarketPrice"]); x[4] = p; x[2] = max(x[2], p); x[3] = min(x[3], p)
        bars.append(x)
    return bars


def history_sym(sym, tf, start=None, end=None, source=None, check_flat=False, name=None, native=None, fill_daily=False):
    """Candles for any Yahoo ticker, aggregated to tf when Yahoo has no such interval."""
    from .public import _base_tf, aggregate
    base, agg = _base_tf(tf, native or TF)
    bars, meta = chart(sym, TF[base], start, end)
    if fill_daily and base == "1D" and (end is None or end >= time.time() - 86400):
        bars = _fill_last_day(sym, bars, meta)
    if check_flat and base[-1] in "mH" and len(bars) >= 30 and flat_share(bars) > FLAT_LIMIT:
        raise ProviderError(f"Yahoo's {base} data for {name or sym} is not real candles ({flat_share(bars):.0%} of bars have high = low): "
                            f"use 15m or higher, or connect MetaTrader 5 / an OANDA token for real 1-minute candles", "QUALITY", 422)
    off = int(meta.get("gmtoffset") or 0)
    if agg:
        bars = aggregate([[b[0] + off] + b[1:] for b in bars], tf)          # bucket in the exchange's local day
        bars = [[b[0] - off] + b[1:] for b in bars]
    if start:
        bars = [b for b in bars if b[0] >= start]
    if end:
        bars = [b for b in bars if b[0] <= end]
    return {"bars": bars, "tf": tf, "native": base, "aggregated": agg, "from": bars[0][0] if bars else start, "to": end or time.time(),
            "source": source or f"Yahoo Finance {sym} · delayed, no key", "src": "yahoo", "delayed": True, "tz_offset": off}


def history(canon, tf, start=None, end=None):
    return history_sym(ticker(canon), tf, start, end, label(canon), check_flat=True, name=canon)


def quote_sym(sym, note=None):
    """Latest price for any Yahoo ticker (one request on daily bars: today's open/high/low and yesterday's close)."""
    bars, m = chart(sym, "1d", time.time() - 12 * 86400)
    ltp = m.get("regularMarketPrice") or (bars[-1][4] if bars else None)
    if ltp is None:
        return None
    t = float(m.get("regularMarketTime") or (bars[-1][0] if bars else time.time()))
    off = int(m.get("gmtoffset") or 0)
    day = lambda x: int((x + off) // 86400)
    today = [b for b in bars if day(b[0]) == day(t)]
    older = [b for b in bars if day(b[0]) < day(t)]
    prev = older[-1][4] if older else (m.get("chartPreviousClose") or m.get("previousClose"))
    cur = today[-1] if today else None
    return {"ltp": float(ltp), "t": t, "close": float(prev) if prev else None,
            "open": cur[1] if cur else None, "high": max(cur[2], ltp) if cur else m.get("regularMarketDayHigh"),
            "low": min(cur[3], ltp) if cur else m.get("regularMarketDayLow"), "vol": m.get("regularMarketVolume") or (cur[5] if cur else None),
            "h52": m.get("fiftyTwoWeekHigh"), "l52": m.get("fiftyTwoWeekLow"),
            "chg": float(ltp) - float(prev) if prev else None,
            "chgp": (float(ltp) / float(prev) - 1) * 100 if prev else None, "src": "yahoo", "note": note or f"Yahoo Finance {sym}"}


def quote(canon):
    """Latest price from the chart endpoint (one request; forex is close to real time, futures ~10 min delayed)."""
    sym = ticker(canon)
    bars, m = chart(sym, "1m", time.time() - 3 * 3600)
    ltp = m.get("regularMarketPrice") or (bars[-1][4] if bars else None)
    if ltp is None:
        return None
    t = m.get("regularMarketTime") or (bars[-1][0] if bars else time.time())
    prev = m.get("chartPreviousClose") or m.get("previousClose")
    return {"ltp": float(ltp), "t": float(t), "close": float(prev) if prev else None, "high": m.get("regularMarketDayHigh"),
            "low": m.get("regularMarketDayLow"), "chg": float(ltp) - float(prev) if prev else None,
            "chgp": (float(ltp) / float(prev) - 1) * 100 if prev else None, "src": "yahoo", "note": label(canon)}

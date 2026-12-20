"""Server-side indicator subset (numpy) for alerts and strategy alerts that must run without a browser.
Definitions match web/js/indicators (Wilder RMA for RSI/ATR/ADX). Values at bar i use bars <= i only."""
import numpy as np


def _nan(n):
    return np.full(n, np.nan)


def sma(x, n):
    x = np.asarray(x, float)
    out = _nan(len(x))
    if len(x) >= n:
        c = np.cumsum(np.insert(x, 0, 0.0))
        out[n - 1:] = (c[n:] - c[:-n]) / n
    return out


def ema(x, n):
    x = np.asarray(x, float)
    out = _nan(len(x))
    if len(x) < n:
        return out
    a = 2 / (n + 1)
    out[n - 1] = x[:n].mean()
    for i in range(n, len(x)):
        out[i] = a * x[i] + (1 - a) * out[i - 1]
    return out


def rma(x, n):
    x = np.asarray(x, float)
    out = _nan(len(x))
    valid = np.where(~np.isnan(x))[0]
    if len(valid) < n:
        return out
    s = valid[0]
    out[s + n - 1] = x[s:s + n].mean()
    for i in range(s + n, len(x)):
        out[i] = (out[i - 1] * (n - 1) + x[i]) / n
    return out


def rsi(c, n=14):
    c = np.asarray(c, float)
    d = np.diff(c, prepend=np.nan)
    up, dn = np.where(d > 0, d, 0.0), np.where(d < 0, -d, 0.0)
    up[0] = dn[0] = np.nan
    au, ad = rma(up, n), rma(dn, n)
    with np.errstate(divide="ignore", invalid="ignore"):
        rs = au / ad
        r = 100 - 100 / (1 + rs)
    r[(ad == 0) & ~np.isnan(au)] = 100.0
    return r


def macd(c, f=12, s=26, sig=9):
    m = ema(c, f) - ema(c, s)
    valid = ~np.isnan(m)
    sg = _nan(len(c))
    if valid.sum() >= sig:
        first = np.argmax(valid)
        sg[first:] = ema(m[first:], sig)
    return m, sg, m - sg


def atr(h, l, c, n=14):
    h, l, c = (np.asarray(v, float) for v in (h, l, c))
    pc = np.roll(c, 1)
    tr = np.maximum(h - l, np.maximum(abs(h - pc), abs(l - pc)))
    tr[0] = h[0] - l[0]
    return rma(tr, n)


def supertrend(h, l, c, n=10, k=3.0):
    h, l, c = (np.asarray(v, float) for v in (h, l, c))
    a = atr(h, l, c, n)
    mid = (h + l) / 2
    ub, lb = mid + k * a, mid - k * a
    fu, fl = ub.copy(), lb.copy()
    dirn = np.ones(len(c))
    st = _nan(len(c))
    for i in range(1, len(c)):
        if np.isnan(a[i]):
            continue
        fu[i] = ub[i] if (np.isnan(fu[i - 1]) or ub[i] < fu[i - 1] or c[i - 1] > fu[i - 1]) else fu[i - 1]
        fl[i] = lb[i] if (np.isnan(fl[i - 1]) or lb[i] > fl[i - 1] or c[i - 1] < fl[i - 1]) else fl[i - 1]
        if np.isnan(st[i - 1]):
            dirn[i] = 1
        elif st[i - 1] == fu[i - 1]:
            dirn[i] = -1 if c[i] > fu[i] else 1
        else:
            dirn[i] = 1 if c[i] < fl[i] else -1
        st[i] = fl[i] if dirn[i] == -1 else fu[i]
    return st, -dirn          # +1 uptrend, -1 downtrend


def adx(h, l, c, n=14):
    h, l, c = (np.asarray(v, float) for v in (h, l, c))
    up = np.diff(h, prepend=np.nan)
    dn = -np.diff(l, prepend=np.nan)
    pdm = np.where((up > dn) & (up > 0), up, 0.0)
    mdm = np.where((dn > up) & (dn > 0), dn, 0.0)
    pdm[0] = mdm[0] = np.nan
    pc = np.roll(c, 1)
    tr = np.maximum(h - l, np.maximum(abs(h - pc), abs(l - pc)))
    tr[0] = np.nan
    atr_ = rma(tr, n)
    with np.errstate(divide="ignore", invalid="ignore"):
        pdi = 100 * rma(pdm, n) / atr_
        mdi = 100 * rma(mdm, n) / atr_
        dx = 100 * abs(pdi - mdi) / (pdi + mdi)
    return rma(dx, n), pdi, mdi


def vwap(t, h, l, c, v):
    """Session VWAP, resets each IST day."""
    import datetime as dt
    ist = dt.timezone(dt.timedelta(hours=5, minutes=30))
    tp = (np.asarray(h) + np.asarray(l) + np.asarray(c)) / 3
    out = _nan(len(c))
    day, pv, vv = None, 0.0, 0.0
    for i in range(len(c)):
        d = dt.datetime.fromtimestamp(t[i], ist).date()
        if d != day:
            day, pv, vv = d, 0.0, 0.0
        pv += tp[i] * v[i]
        vv += v[i]
        out[i] = pv / vv if vv else tp[i]
    return out


def series(name, bars, p):
    """Resolve an operand of the strategy-rule format to a numpy array."""
    t, o, h, l, c, v = (np.array([b[i] for b in bars], float) for i in range(6))
    src = {"close": c, "open": o, "high": h, "low": l, "volume": v, "hl2": (h + l) / 2, "hlc3": (h + l + c) / 3}
    n = int(p.get("length", 14) or 14)
    s = src.get(p.get("source", "close"), c)
    if name in src:
        return src[name]
    if name == "sma":
        return sma(s, n)
    if name == "ema":
        return ema(s, n)
    if name == "rsi":
        return rsi(s, n)
    if name in ("macd", "macd_signal", "macd_hist"):
        m, sg, hi = macd(s, int(p.get("fast", 12)), int(p.get("slow", 26)), int(p.get("signal", 9)))
        return {"macd": m, "macd_signal": sg, "macd_hist": hi}[name]
    if name == "atr":
        return atr(h, l, c, n)
    if name in ("adx", "plus_di", "minus_di"):
        a, pdi, mdi = adx(h, l, c, n)
        return {"adx": a, "plus_di": pdi, "minus_di": mdi}[name]
    if name in ("supertrend", "supertrend_dir"):
        st, d = supertrend(h, l, c, int(p.get("length", 10)), float(p.get("factor", 3)))
        return st if name == "supertrend" else d
    if name == "vwap":
        return vwap(t, h, l, c, v)
    if name == "volume_sma":
        return sma(v, n)
    raise ValueError(f"unknown series {name}")


def _operand(x, bars):
    if isinstance(x, (int, float)):
        return np.full(len(bars), float(x))
    return series(x.get("ind") or x.get("name"), bars, x.get("params") or {}) * float(x.get("mult", 1) or 1)


def eval_cond(node, bars):
    """Strategy rule tree -> boolean array. Node: {"all":[...]} | {"any":[...]} | {"not":node} |
    {"left": operand, "op": ">"|"<"|">="|"<="|"crosses_above"|"crosses_below", "right": operand}."""
    n = len(bars)
    if "all" in node:
        r = np.ones(n, bool)
        for k in node["all"]:
            r &= eval_cond(k, bars)
        return r
    if "any" in node:
        r = np.zeros(n, bool)
        for k in node["any"]:
            r |= eval_cond(k, bars)
        return r
    if "not" in node:
        return ~eval_cond(node["not"], bars)
    a, b = _operand(node["left"], bars), _operand(node["right"], bars)
    op = node["op"]
    with np.errstate(invalid="ignore"):
        if op == ">":
            r = a > b
        elif op == "<":
            r = a < b
        elif op == ">=":
            r = a >= b
        elif op == "<=":
            r = a <= b
        elif op in ("crosses_above", "crosses_below"):
            pa, pb = np.roll(a, 1), np.roll(b, 1)
            r = (pa <= pb) & (a > b) if op == "crosses_above" else (pa >= pb) & (a < b)
            r[0] = False
        else:
            raise ValueError(op)
    return r & ~np.isnan(a) & ~np.isnan(b)

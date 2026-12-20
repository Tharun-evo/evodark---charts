"""Timeframes: which are native to the provider and how the rest are built from native bars.
Bars are keyed by their open time (UTC epoch seconds). Intraday buckets are anchored to the exchange's session
open in IST, so a 4H bar on NSE covers 09:15-13:15 and 13:15-15:30 (the last bar of a session is shorter)."""
import datetime as dt

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))

# id -> (unit, count)
ALL = ["1s", "5s", "10s", "15s", "30s", "45s",
       "1m", "2m", "3m", "5m", "10m", "15m", "20m", "30m", "45m",
       "1H", "2H", "3H", "4H", "6H", "8H", "12H",
       "1D", "2D", "3D", "1W", "2W", "3W", "1M", "3M", "6M", "12M"]

NATIVE = {"1m": "ONE_MINUTE", "3m": "THREE_MINUTE", "5m": "FIVE_MINUTE", "10m": "TEN_MINUTE",
          "15m": "FIFTEEN_MINUTE", "30m": "THIRTY_MINUTE", "1H": "ONE_HOUR", "1D": "ONE_DAY"}
MAX_DAYS = {"1m": 30, "3m": 60, "5m": 100, "10m": 100, "15m": 200, "30m": 200, "1H": 400, "1D": 2000}
DEFAULT_DAYS = {"1m": 30, "3m": 60, "5m": 100, "10m": 100, "15m": 200, "30m": 200, "1H": 400, "1D": 365 * 10}   # one Angel request each (1D: two)

SESSION_OPEN = {"NSE": (9, 15), "BSE": (9, 15), "NFO": (9, 15), "BFO": (9, 15), "MCX": (9, 0), "CDS": (9, 0)}


def parse(tf):
    if tf not in ALL and not _custom_ok(tf):
        raise ValueError(f"unsupported timeframe {tf}")
    n, u = int(tf[:-1]), tf[-1]
    return n, u


def _custom_ok(tf):
    try:
        n, u = int(tf[:-1]), tf[-1]
    except ValueError:
        return False
    return u in "smHDWM" and 1 <= n <= {"s": 59, "m": 720, "H": 24, "D": 30, "W": 12, "M": 24}[u]


def seconds(tf):
    n, u = parse(tf)
    return n * {"s": 1, "m": 60, "H": 3600, "D": 86400, "W": 604800, "M": 2592000}[u]


def base_for(tf):
    """(native tf to fetch, needs aggregation?) — None for tick-built second bars."""
    if tf in NATIVE:
        return tf, False
    n, u = parse(tf)
    if u == "s":
        return None, True
    if u == "m":
        for b in ("30m", "15m", "10m", "5m", "3m", "1m"):
            if n % int(b[:-1]) == 0:
                return b, True
    if u == "H":
        return "1H", True
    return "1D", True


def bucket(t, tf, exch="NSE"):
    """Open time of the bucket of timeframe `tf` that contains bar time t."""
    n, u = parse(tf)
    d = dt.datetime.fromtimestamp(t, IST)
    if u in "smH":
        step = n * {"s": 1, "m": 60, "H": 3600}[u]
        h, m = SESSION_OPEN.get(exch, (9, 15))
        anchor = d.replace(hour=h, minute=m, second=0, microsecond=0)
        if d < anchor:
            anchor -= dt.timedelta(days=1)
        off = int((d - anchor).total_seconds()) // step * step
        return int(anchor.timestamp()) + off
    day = d.replace(hour=0, minute=0, second=0, microsecond=0)
    if u == "D":
        if n == 1:
            return int(day.timestamp())
        # multi-day: groups of n trading days are built in aggregate(); here use calendar day
        return int(day.timestamp())
    if u == "W":
        mon = day - dt.timedelta(days=day.weekday())
        if n > 1:
            epoch_mon = dt.datetime(2000, 1, 3, tzinfo=IST)
            wk = (mon - epoch_mon).days // 7
            mon = epoch_mon + dt.timedelta(weeks=wk - wk % n)
        return int(mon.timestamp())
    if u == "M":
        idx = (d.year * 12 + d.month - 1)
        idx -= idx % n
        return int(dt.datetime(idx // 12, idx % 12 + 1, 1, tzinfo=IST).timestamp())
    raise ValueError(tf)


def aggregate(bars, tf, exch="NSE"):
    """bars: list of [t,o,h,l,c,v] sorted ascending (native). Returns bars of timeframe tf."""
    n, u = parse(tf)
    out = []
    if u == "D" and n > 1:
        for i in range(0, len(bars), n):            # groups of n trading days
            g = bars[i:i + n]
            out.append([g[0][0], g[0][1], max(x[2] for x in g), min(x[3] for x in g), g[-1][4], sum(x[5] for x in g)])
        return out
    cur = None
    for t, o, h, l, c, v in bars:
        b = bucket(t, tf, exch)
        if cur and cur[0] == b:
            cur[2] = max(cur[2], h)
            cur[3] = min(cur[3], l)
            cur[4] = c
            cur[5] += v
        else:
            if cur:
                out.append(cur)
            cur = [b, o, h, l, c, v]
    if cur:
        out.append(cur)
    return out

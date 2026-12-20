"""Stock screener data (TradingView-style screener over every NSE stock).

Sources, each cached and refreshed only when someone has the screener open (no timers):
  * Live price / change / volume / day range / 52W range: Angel One FULL quotes, 50 instruments per request,
    refreshed when older than QUOTE_TTL. Fetched biggest companies first, so the top of the table fills first.
  * Fundamentals (market cap, P/E, EPS, dividends, sector, industry, beta, PEG, P/S, analyst rating, earnings dates):
    Yahoo Finance v7 quote batch (QUOTE_BATCH symbols per call, cookie + crumb), cached FUND_TTL.
  * Deeper fundamentals (margins, ROE/ROA, growth, debt, cash flow, analyst targets, TTM statements):
    Yahoo quoteSummary + fundamentals-timeseries, one symbol per call, a few at a time, cached FUND_TTL.
  * Daily bars for technicals: Angel One daily candles when they are already cached by the app (the Angel candle API
    allows about 30 calls a minute here, far too slow for ~3,000 stocks), otherwise Yahoo's daily chart (2 years).
    Today's bar is always rebuilt from the live Angel quote, only when the stock traded today.
  * Long performance (5Y / 10Y / All time): Yahoo monthly chart, cached LONG_TTL.

No value is ever invented: a field that a source did not supply is simply absent from the row (the UI shows "—").
Technical ratings follow TradingView's published method (average of moving-average votes and oscillator votes);
the vote code below is our own implementation."""
import calendar
import concurrent.futures as cf
import datetime as dt
import gzip
import json
import math
import threading
import time
import urllib.parse

import numpy as np

from . import config, universe
from .providers.angel import instruments as I

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
DIR = config.DATA / "screener"
BARS_DIR = DIR / "bars"
QUOTE_TTL = 45
FUND_TTL = 6 * 3600
LONG_TTL = 7 * 86400
QUOTE_BATCH = 150
Y_WORKERS = 6
SERIES = ("EQ", "BE", "BZ", "SM", "ST")
W = 320                     # daily bars per symbol in the technicals matrix (SMA 200 + warm-up)

_LOCK = threading.RLock()
ROWS = {}                   # symbol -> row dict (only fields we really have)
VER = {"v": 0}
_ROWV = {}                  # symbol -> version of its last change
_FV = {}                    # symbol -> {field: version} (so polls send only changed fields)
_BAR_FAIL = {}              # symbol -> time of the last failed bars fetch (retried after 6 h)
JOBS = {k: {"running": False, "done": 0, "total": 0, "t": 0, "error": None, "started": None}
        for k in ("quotes", "fund", "deep", "bars", "tech")}
_BARS = {}                  # symbol -> {"t": np.array, "o","h","l","c","v", "src", "month": (t, c)}
_FUND_AT = {"t": 0}
_DEEP_AT = {}               # symbol -> fetched epoch
_QUOTE_AT = {"t": 0}
_TECH_AT = {"t": 0, "qv": -1}
_LOADED = {"disk": False}


# ---------------------------------------------------------------- helpers
def _num(v):
    if isinstance(v, dict):
        v = v.get("raw")
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _put(sym, **fields):
    """Merge real values into a row (None values are dropped, never stored)."""
    with _LOCK:
        r = ROWS.get(sym)
        if r is None:
            return
        changed = []
        for k, v in fields.items():
            if v is None:
                if k in r:
                    del r[k]
                    changed.append(k)
                continue
            if isinstance(v, float):
                v = round(v, 4) if abs(v) < 1e6 else round(v)
            if r.get(k) != v:
                r[k] = v
                changed.append(k)
        if changed:
            VER["v"] += 1
            _ROWV[sym] = VER["v"]
            fv = _FV.setdefault(sym, {})
            for k in changed:
                fv[k] = VER["v"]


def ysym(sym):
    return sym + ".NS"


def now_ist():
    return dt.datetime.now(IST)


def last_cut(now=None):
    """Most recent 15:40 IST: daily bars fetched after this are complete up to the last session."""
    now = now or now_ist()
    cut = now.replace(hour=15, minute=40, second=0, microsecond=0)
    if now < cut:
        cut -= dt.timedelta(days=1)
    return cut.timestamp()


def _save_json(path, obj):
    DIR.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, separators=(",", ":")))
    tmp.replace(path)


# ---------------------------------------------------------------- universe
def instruments():
    """Every NSE stock in the Angel One master (series EQ, BE, BZ, SM, ST), one per symbol."""
    I.ensure()
    seen, out = {}, []
    for i in I.LIST:
        if i["exch"] != "NSE" or i["type"] != "EQ":
            continue
        ser = i["symbol"].rsplit("-", 1)[-1] if "-" in i["symbol"] else "EQ"
        if ser not in SERIES:
            continue
        d = i["display"]
        if d in seen:
            if SERIES.index(ser) < SERIES.index(seen[d]["ser"]):
                seen[d].update(key=i["key"], ser=ser)
            continue
        row = {"s": d, "k": i["key"], "ser": ser}
        seen[d] = row
        out.append(row)
    return out


def _names():
    """Company name and NSE industry from the broadest cached NSE index list."""
    out = {}
    for name in ("NIFTY500", "NIFTYTOTALMARKET"):
        try:
            data, _ = universe._load(name)
        except Exception:
            continue
        for r in data:
            out.setdefault(r["symbol"], (r.get("name"), r.get("industry")))
    return out


def ensure_rows():
    with _LOCK:
        if ROWS:
            return
        names = _names()
        for r in instruments():
            nm = names.get(r["s"])
            row = dict(r)
            if nm:
                if nm[0]:
                    row["n"] = nm[0]
                if nm[1]:
                    row["nind"] = nm[1]
            ROWS[r["s"]] = row
        VER["v"] += 1
        for s in ROWS:
            _ROWV[s] = VER["v"]
    _load_disk()


# ---------------------------------------------------------------- disk cache
def _load_disk():
    if _LOADED["disk"]:
        return
    _LOADED["disk"] = True
    p = DIR / "fund.json"
    if p.exists():
        try:
            d = json.loads(p.read_text())
            _FUND_AT["t"] = d.get("t", 0)
            for s, f in d.get("rows", {}).items():
                _put(s, **f)
        except Exception:
            pass
    p = DIR / "deep.json"
    if p.exists():
        try:
            d = json.loads(p.read_text())
            for s, (t, f) in d.items():
                _DEEP_AT[s] = t
                _put(s, **f)
        except Exception:
            pass
    if BARS_DIR.exists():
        for f in BARS_DIR.glob("*.json.gz"):
            try:
                b = json.loads(gzip.decompress(f.read_bytes()))
                _BARS[b["s"]] = _bars_np(b)
            except Exception:
                continue


def _bars_np(b):
    a = np.array(b.get("d") or [], dtype=float).reshape(-1, 6)
    m = np.array(b.get("m") or [], dtype=float).reshape(-1, 2)
    return {"t": a[:, 0], "o": a[:, 1], "h": a[:, 2], "l": a[:, 3], "c": a[:, 4], "v": a[:, 5], "src": b.get("src"),
            "at": b.get("at", 0), "mat": b.get("mat", 0), "mt": m[:, 0], "mc": m[:, 1]}


# ---------------------------------------------------------------- job runner
def _start(kind, fn, total):
    j = JOBS[kind]
    with _LOCK:
        if j["running"]:
            return False
        j.update(running=True, done=0, total=total, error=None, started=time.time())

    def run():
        try:
            fn(j)
        except Exception as e:                       # keep the error visible in the status line
            j["error"] = str(e)[:200]
        finally:
            j["running"] = False
            j["t"] = time.time()

    threading.Thread(target=run, daemon=True, name="screener-" + kind).start()
    return True


def _by_cap():
    with _LOCK:
        rows = list(ROWS.values())
    return [r["s"] for r in sorted(rows, key=lambda r: -(r.get("mc") or 0))]


# ---------------------------------------------------------------- quotes (Angel One)
def _quotes_job(prov):
    def fn(j):
        syms = _by_cap()
        keys = [ROWS[s]["k"] for s in syms]
        by_key = {ROWS[s]["k"]: s for s in syms}
        j["total"] = len(keys)
        for i in range(0, len(keys), 50):
            chunk = keys[i:i + 50]
            try:
                qs = prov.quotes(chunk, "FULL")
            except Exception as e:
                j["error"] = str(e)[:200]
                qs = {}
            for k, q in qs.items():
                s = by_key.get(k)
                if not s or q.get("error"):
                    continue
                _put(s, p=_num(q.get("ltp")), ch=_num(q.get("chg")), chp=_num(q.get("chgp")), v=_num(q.get("vol")),
                     o=_num(q.get("open")) or None, hi=_num(q.get("high")) or None, lo=_num(q.get("low")) or None,
                     pc=_num(q.get("close")) or None, h52q=_num(q.get("h52")) or None, l52q=_num(q.get("l52")) or None,
                     uc=_num(q.get("uc")), lc=_num(q.get("lc")), tt=q.get("trade_time"), qt=time.time())
            j["done"] = min(len(keys), i + 50)
        _QUOTE_AT["t"] = time.time()
    return fn


# ---------------------------------------------------------------- Yahoo v7 batch fundamentals
V7_FIELDS = ("shortName,longName,quoteType,marketCap,trailingPE,forwardPE,epsTrailingTwelveMonths,epsForward,epsCurrentYear,"
             "dividendYield,trailingAnnualDividendYield,trailingAnnualDividendRate,dividendRate,bookValue,priceToBook,"
             "sharesOutstanding,averageAnalystRating,earningsTimestamp,earningsTimestampStart,earningsTimestampEnd,"
             "isEarningsDateEstimate,beta,sector,industry,pegRatio,priceToSales,ebitda,revenue,totalCash,floatShares,"
             "exDividendDate,averageDailyVolume10Day,averageDailyVolume3Month,fiftyTwoWeekHigh,fiftyTwoWeekLow")


def _yahoo():
    from . import research
    return research.YAHOO


def parse_v7(r):
    """One Yahoo v7 quote result -> our row fields (real values only)."""
    ar = r.get("averageAnalystRating")
    arn = None
    if isinstance(ar, str) and "-" in ar:
        arn = _num(ar.split("-", 1)[0].strip())
    qt = r.get("quoteType")
    dy = _num(r.get("dividendYield"))
    dyt = _num(r.get("trailingAnnualDividendYield"))
    return {
        "n": r.get("longName") or r.get("shortName"), "qtype": qt,
        "mc": _num(r.get("marketCap")), "pe": _num(r.get("trailingPE")), "fpe": _num(r.get("forwardPE")),
        "eps": _num(r.get("epsTrailingTwelveMonths")), "epsf": _num(r.get("epsForward")), "epscy": _num(r.get("epsCurrentYear")),
        "dyi": dy, "dyt": None if dyt is None else dyt * 100, "dps": _num(r.get("trailingAnnualDividendRate")),
        "dpsi": _num(r.get("dividendRate")), "bv": _num(r.get("bookValue")), "pb": _num(r.get("priceToBook")),
        "sh": _num(r.get("sharesOutstanding")), "ar": arn,
        "erl": _num(r.get("earningsTimestamp")), "ern": _num(r.get("earningsTimestampStart")),
        "erest": bool(r.get("isEarningsDateEstimate")) if r.get("earningsTimestampStart") else None,
        "beta": _num(r.get("beta")), "sec": r.get("sector") or None, "ind": r.get("industry") or None,
        "peg": _num(r.get("pegRatio")), "ps": _num(r.get("priceToSales")), "ebitda": _num(r.get("ebitda")),
        "rev": _num(r.get("revenue")), "cash": _num(r.get("totalCash")), "flt": _num(r.get("floatShares")),
        "exd": _num(r.get("exDividendDate")), "av10y": _num(r.get("averageDailyVolume10Day")),
        "av3m": _num(r.get("averageDailyVolume3Month")),
    }


def _fund_job():
    def fn(j):
        syms = list(ROWS)
        j["total"] = len(syms)
        saved = {}
        y = _yahoo()
        for i in range(0, len(syms), QUOTE_BATCH):
            chunk = syms[i:i + QUOTE_BATCH]
            q = urllib.parse.quote(",".join(ysym(s) for s in chunk), safe=",")
            try:
                d = y.get(f"/v7/finance/quote?symbols={q}&fields={V7_FIELDS}")
            except Exception as e:
                j["error"] = str(e)[:200]
                time.sleep(2)
                continue
            for r in (d.get("quoteResponse") or {}).get("result") or []:
                s = str(r.get("symbol", ""))
                if not s.endswith(".NS"):
                    continue
                s = s[:-3]
                if s not in ROWS:
                    continue
                f = {k: v for k, v in parse_v7(r).items() if v is not None}
                saved[s] = f
                _put(s, **f)
            j["done"] = min(len(syms), i + QUOTE_BATCH)
        if saved:
            _FUND_AT["t"] = time.time()
            _save_json(DIR / "fund.json", {"t": _FUND_AT["t"], "rows": saved})
    return fn


# ---------------------------------------------------------------- Yahoo per-symbol deep fundamentals
SUMMARY = "financialData,defaultKeyStatistics,summaryDetail,calendarEvents"
TS = ("trailingDilutedEPS,quarterlyDilutedEPS,trailingTotalRevenue,quarterlyTotalRevenue,trailingPretaxIncome,"
      "trailingOperatingIncome,trailingGrossProfit,trailingNetIncome,trailingEBITDA,quarterlyTotalAssets,"
      "quarterlyCurrentAssets,quarterlyTotalLiabilitiesNetMinorityInterest,quarterlyTotalDebt,quarterlyNetDebt,"
      "quarterlyStockholdersEquity,quarterlyCashAndCashEquivalents,trailingOperatingCashFlow,trailingFreeCashFlow,"
      "trailingCapitalExpenditure,trailingInvestingCashFlow,trailingFinancingCashFlow,annualDividendsPerShare")


def parse_summary(doc):
    res = (((doc or {}).get("quoteSummary") or {}).get("result") or [None])[0] or {}
    fd, ks, sd = res.get("financialData") or {}, res.get("defaultKeyStatistics") or {}, res.get("summaryDetail") or {}
    ce = (res.get("calendarEvents") or {})
    pct = lambda v: None if _num(v) is None else _num(v) * 100
    earn = ((ce.get("earnings") or {}).get("earningsDate") or [])
    f = {
        "roe": pct(fd.get("returnOnEquity")), "roa": pct(fd.get("returnOnAssets")), "gm": pct(fd.get("grossMargins")),
        "om": pct(fd.get("operatingMargins")), "nm": pct(fd.get("profitMargins")), "ebm": pct(fd.get("ebitdaMargins")),
        "revgq": pct(fd.get("revenueGrowth")), "epsgq": pct(fd.get("earningsGrowth")),
        "tmean": _num(fd.get("targetMeanPrice")), "thigh": _num(fd.get("targetHighPrice")), "tlow": _num(fd.get("targetLowPrice")),
        "tmed": _num(fd.get("targetMedianPrice")), "nan": _num(fd.get("numberOfAnalystOpinions")),
        "recm": _num(fd.get("recommendationMean")),
        "debt": _num(fd.get("totalDebt")), "cashd": _num(fd.get("totalCash")), "de": _num(fd.get("debtToEquity")),
        "cr": _num(fd.get("currentRatio")), "qr": _num(fd.get("quickRatio")), "fcfy": _num(fd.get("freeCashflow")),
        "ocfy": _num(fd.get("operatingCashflow")), "revd": _num(fd.get("totalRevenue")), "gpy": _num(fd.get("grossProfits")),
        "rps": _num(fd.get("revenuePerShare")), "cps": _num(fd.get("totalCashPerShare")),
        "ev": _num(ks.get("enterpriseValue")), "evr": _num(ks.get("enterpriseToRevenue")), "eve": _num(ks.get("enterpriseToEbitda")),
        "pegk": _num(ks.get("pegRatio")), "betak": _num(ks.get("beta")), "niy": _num(ks.get("netIncomeToCommon")),
        "insd": pct(ks.get("heldPercentInsiders")), "inst": pct(ks.get("heldPercentInstitutions")),
        "mrq": _num(ks.get("mostRecentQuarter")), "fye": _num(ks.get("lastFiscalYearEnd")),
        "payout": pct(sd.get("payoutRatio")), "dy5": _num(sd.get("fiveYearAvgDividendYield")),
        "exdd": _num(sd.get("exDividendDate")) or _num(ce.get("exDividendDate")),
        "ern2": _num(earn[0]) if earn else None,
    }
    return f


def _ts_series(doc):
    out = {}
    for r in ((doc or {}).get("timeseries") or {}).get("result") or []:
        k = ((r.get("meta") or {}).get("type") or [None])[0]
        vals = []
        for x in r.get(k) or []:
            if not x:
                continue
            v = _num((x.get("reportedValue") or {}).get("raw"))
            if v is None:
                continue
            try:
                d = dt.date.fromisoformat(x.get("asOfDate"))
            except (TypeError, ValueError):
                continue
            vals.append((d, v))
        if k:
            out[k] = sorted(vals)
    return out


def _yoy(series, latest):
    """Value about one year before the latest date (±20 days), else None."""
    if not series or not latest:
        return None
    d0, _ = latest
    best = None
    for d, v in series:
        gap = abs((d0 - d).days - 365)
        if gap <= 20 and (best is None or gap < best[0]):
            best = (gap, v)
    return best[1] if best else None


def _growth(cur, prev):
    if cur is None or prev is None or prev == 0:
        return None
    return (cur - prev) / abs(prev) * 100


def parse_ts(doc):
    s = _ts_series(doc)
    last = lambda k: s[k][-1] if s.get(k) else None
    val = lambda k: (last(k) or (None, None))[1]
    f = {}
    eps = last("trailingDilutedEPS")
    if eps:
        f["epsttm"] = eps[1]
        prev = _yoy(s.get("trailingDilutedEPS"), eps)
        if prev is None:                              # 8 consecutive quarters also give TTM YoY
            q = s.get("quarterlyDilutedEPS") or []
            if len(q) >= 8 and (q[-1][0] - q[-8][0]).days < 700:
                prev = sum(v for _, v in q[-8:-4])
                cur = sum(v for _, v in q[-4:])
                if q[-1][0] == eps[0]:
                    f["epsg"] = _growth(cur, prev)
        else:
            f["epsg"] = _growth(eps[1], prev)
        f["fpe_d"] = eps[0].isoformat()
    rv = last("trailingTotalRevenue")
    if rv:
        f["revttm"] = rv[1]
        f["revg"] = _growth(rv[1], _yoy(s.get("trailingTotalRevenue"), rv))
        f["fpe_d"] = max(f.get("fpe_d") or "", rv[0].isoformat())
    for k, name in (("trailingPretaxIncome", "pti"), ("trailingOperatingIncome", "opi"), ("trailingGrossProfit", "gpt"),
                    ("trailingNetIncome", "nit"), ("trailingEBITDA", "ebitdat"), ("quarterlyTotalAssets", "ta"),
                    ("quarterlyCurrentAssets", "ca"), ("quarterlyTotalLiabilitiesNetMinorityInterest", "tl"),
                    ("quarterlyTotalDebt", "tdq"), ("quarterlyNetDebt", "ndq"), ("quarterlyStockholdersEquity", "eq"),
                    ("quarterlyCashAndCashEquivalents", "cashq"), ("trailingOperatingCashFlow", "ocf"),
                    ("trailingFreeCashFlow", "fcf"), ("trailingCapitalExpenditure", "capex"),
                    ("trailingInvestingCashFlow", "icf"), ("trailingFinancingCashFlow", "fncf"),
                    ("annualDividendsPerShare", "dpsa")):
        v = val(k)
        if v is not None:
            f[name] = v
    nit = last("trailingNetIncome")
    if nit:
        f["nig"] = _growth(nit[1], _yoy(s.get("trailingNetIncome"), nit))
    dpa = s.get("annualDividendsPerShare") or []
    if len(dpa) >= 2:
        f["dpsg"] = _growth(dpa[-1][1], dpa[-2][1])
    q = s.get("quarterlyTotalAssets") or s.get("quarterlyStockholdersEquity") or []
    if q:
        f["bsd"] = q[-1][0].isoformat()
    return f


def _deep_one(sym):
    y = _yahoo()
    f = {}
    ys = urllib.parse.quote(ysym(sym))
    try:
        f.update(parse_summary(y.get(f"/v10/finance/quoteSummary/{ys}?modules={SUMMARY}")))
    except Exception as e:
        if "429" in str(e) or "rate" in str(e).lower():
            raise
    now = int(time.time())
    try:
        f.update(parse_ts(y.get(f"/ws/fundamentals-timeseries/v1/finance/timeseries/{ys}?symbol={ys}&type={TS}"
                                f"&period1={now - 3 * 365 * 86400}&period2={now}", crumb=False)))
    except Exception as e:
        if "429" in str(e):
            raise
    return {k: v for k, v in f.items() if v is not None}


def _deep_job():
    def fn(j):
        now = time.time()
        syms = [s for s in _by_cap() if now - _DEEP_AT.get(s, 0) > FUND_TTL
                and ROWS[s].get("qtype") in (None, "EQUITY") and (ROWS[s].get("mc") or ROWS[s].get("qtype"))]
        j["total"] = len(syms)
        store = {}
        p = DIR / "deep.json"
        if p.exists():
            try:
                store = json.loads(p.read_text())
            except Exception:
                store = {}
        done = 0
        with cf.ThreadPoolExecutor(Y_WORKERS) as ex:
            for i in range(0, len(syms), Y_WORKERS * 4):
                chunk = syms[i:i + Y_WORKERS * 4]
                futs = {ex.submit(_deep_one, s): s for s in chunk}
                limited = False
                for fu in cf.as_completed(futs):
                    s = futs[fu]
                    try:
                        f = fu.result()
                    except Exception as e:
                        j["error"] = str(e)[:200]
                        limited = True
                        continue
                    _DEEP_AT[s] = time.time()
                    store[s] = [_DEEP_AT[s], f]
                    _put(s, **f)
                    done += 1
                j["done"] = min(len(syms), i + len(chunk))
                if i % (Y_WORKERS * 40) == 0 or limited:
                    _save_json(p, store)
                if limited:
                    time.sleep(20)                     # Yahoo is throttling: back off before the next chunk
        _save_json(p, store)
    return fn


# ---------------------------------------------------------------- daily bars (Angel cache first, Yahoo otherwise)
def _angel_cached(key):
    from . import db
    end = int(now_ist().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()) - 1
    rows = db.q("SELECT t,o,h,l,c,v FROM candles WHERE key=? AND tf='1D' AND t>=? AND t<=? ORDER BY t",
                (key, end - 480 * 86400, end))
    return [[r["t"], r["o"], r["h"], r["l"], r["c"], r["v"]] for r in rows]


def parse_chart(doc, drop_today=True):
    res = (((doc or {}).get("chart") or {}).get("result") or [None])[0] or {}
    ts = res.get("timestamp") or []
    q = ((res.get("indicators") or {}).get("quote") or [{}])[0]
    today = now_ist().date()
    out = []
    for i, t in enumerate(ts):
        try:
            o, h, l, c, v = (q[k][i] for k in ("open", "high", "low", "close", "volume"))
        except (KeyError, IndexError, TypeError):
            continue
        if None in (o, h, l, c) or l <= 0:
            continue
        d = dt.datetime.fromtimestamp(t, IST)
        if drop_today and d.date() == today:
            continue                                   # today's bar comes from the live Angel quote
        day0 = int(d.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
        out.append([day0, float(o), float(h), float(l), float(c), float(v or 0)])
    return out


def _bars_one(sym, key, need_daily, need_month):
    y = _yahoo()
    old = _BARS.get(sym)
    rec = {"s": sym}
    if need_daily:
        ang = _angel_cached(key)
        if len(ang) >= 250 and ang[-1][0] >= last_cut() - 6 * 86400:
            rec.update(d=ang, src="Angel One")
        else:
            d = y.get(f"/v8/finance/chart/{urllib.parse.quote(ysym(sym))}?range=2y&interval=1d", crumb=False)
            rec.update(d=parse_chart(d), src="Yahoo")
        rec["at"] = time.time()
    elif old is not None:
        rec.update(d=np.column_stack([old[k] for k in ("t", "o", "h", "l", "c", "v")]).tolist(), src=old["src"], at=old["at"])
    if need_month:
        d = y.get(f"/v8/finance/chart/{urllib.parse.quote(ysym(sym))}?range=max&interval=1mo", crumb=False)
        rec["m"] = [[b[0], b[4]] for b in parse_chart(d, drop_today=False)]
        rec["mat"] = time.time()
    elif old is not None:
        rec.update(m=np.column_stack([old["mt"], old["mc"]]).tolist(), mat=old["mat"])
    BARS_DIR.mkdir(parents=True, exist_ok=True)
    (BARS_DIR / f"{sym.replace('/', '_')}.json.gz").write_bytes(gzip.compress(json.dumps(rec, separators=(",", ":")).encode()))
    _BARS[sym] = _bars_np(rec)


def _bars_todo():
    cut, now = last_cut(), time.time()
    todo = []
    for s in _by_cap():
        r = ROWS[s]
        if r.get("qtype") != "EQUITY" or now - _BAR_FAIL.get(s, 0) < 6 * 3600:
            continue
        b = _BARS.get(s)
        nd = b is None or b["at"] < cut
        nm = b is None or now - b["mat"] > LONG_TTL
        if nd or nm:
            todo.append((s, r["k"], nd, nm))
    return todo


def _bars_job():
    def fn(j):
        todo = _bars_todo()
        j["total"] = len(todo)
        with cf.ThreadPoolExecutor(Y_WORKERS) as ex:
            for i in range(0, len(todo), Y_WORKERS * 4):
                chunk = todo[i:i + Y_WORKERS * 4]
                futs = [(ex.submit(_bars_one, *t), t[0]) for t in chunk]
                limited = False
                for fu, s in futs:
                    try:
                        fu.result()
                    except Exception as e:
                        j["error"] = f"{s}: {str(e)[:160]}"
                        limited = limited or "429" in str(e)
                        if not limited:
                            _BAR_FAIL[s] = time.time()
                j["done"] = min(len(todo), i + len(chunk))
                if limited:
                    time.sleep(20)
                if i % (Y_WORKERS * 40) == 0:
                    compute_tech()
        compute_tech(force=True)
    return fn


# ---------------------------------------------------------------- vectorised technicals
def _roll(X, n, fn):
    """Rolling reduction over the last axis (window n), NaN where the window is incomplete."""
    out = np.full(X.shape, np.nan)
    if X.shape[1] >= n:
        win = np.lib.stride_tricks.sliding_window_view(X, n, axis=1)
        with np.errstate(all="ignore"):
            out[:, n - 1:] = fn(win, axis=2)
    return out


def sma(X, n):
    return _roll(X, n, np.mean)


def rsum(X, n):
    return _roll(X, n, np.sum)


def ema(X, n, alpha=None):
    a = alpha if alpha is not None else 2.0 / (n + 1)
    out = np.full(X.shape, np.nan)
    prev = np.full(X.shape[0], np.nan)
    for j in range(X.shape[1]):
        x = X[:, j]
        nxt = np.where(np.isnan(prev), x, a * x + (1 - a) * prev)
        nxt = np.where(np.isnan(x), prev, nxt)
        out[:, j] = nxt
        prev = nxt
    return out


def rma(X, n):
    return ema(X, n, alpha=1.0 / n)


def wma(X, n):
    w = np.arange(1, n + 1, dtype=float)
    return _roll(X, n, lambda win, axis: (win * w).sum(axis=axis) / w.sum())


def shift(X, k=1):
    out = np.full(X.shape, np.nan)
    out[:, k:] = X[:, :-k]
    return out


def stack(series_list, width=W):
    """Right-align per-symbol arrays into an (n x width) matrix padded with NaN on the left."""
    M = np.full((len(series_list), width), np.nan)
    for i, a in enumerate(series_list):
        a = a[-width:]
        if len(a):
            M[i, width - len(a):] = a
    return M


def indicators(O, H, L, C, V):
    """All screener indicators on aligned matrices. Returns dict of (n x W) arrays."""
    with np.errstate(all="ignore"):
        R = {}
        Cp = shift(C)
        for n in (10, 20, 30, 50, 100, 200):
            R[f"sma{n}"] = sma(C, n)
            R[f"ema{n}"] = ema(C, n)
        R["sma5"], R["ema5"] = sma(C, 5), ema(C, 5)
        # RSI 14
        d = C - Cp
        up, dn = rma(np.where(d > 0, d, 0.0) + 0 * d, 14), rma(np.where(d < 0, -d, 0.0) + 0 * d, 14)
        R["rsi"] = np.where(dn == 0, 100.0, 100 - 100 / (1 + up / dn))
        R["rsi7"] = None
        # Stochastic 14,3,3
        hh, ll = _roll(H, 14, np.max), _roll(L, 14, np.min)
        k_raw = 100 * (C - ll) / (hh - ll)
        R["stk"] = sma(k_raw, 3)
        R["std"] = sma(R["stk"], 3)
        # CCI 20
        tp = (H + L + C) / 3
        tps = sma(tp, 20)
        md = _roll(tp, 20, lambda w, axis: np.mean(np.abs(w - w.mean(axis=axis, keepdims=True)), axis=axis))
        R["cci"] = (tp - tps) / (0.015 * md)
        # ADX 14
        upm, dnm = H - shift(H), shift(L) - L
        pdm = np.where((upm > dnm) & (upm > 0), upm, 0.0) + 0 * upm
        mdm = np.where((dnm > upm) & (dnm > 0), dnm, 0.0) + 0 * dnm
        tr = np.fmax(H - L, np.fmax(np.abs(H - Cp), np.abs(L - Cp)))
        atr = rma(tr, 14)
        R["atr"] = atr
        R["pdi"], R["mdi"] = 100 * rma(pdm, 14) / atr, 100 * rma(mdm, 14) / atr
        dx = 100 * np.abs(R["pdi"] - R["mdi"]) / (R["pdi"] + R["mdi"])
        R["adx"] = rma(dx, 14)
        # Awesome oscillator, momentum, MACD
        hl2 = (H + L) / 2
        R["ao"] = sma(hl2, 5) - sma(hl2, 34)
        R["mom"] = C - shift(C, 10)
        R["macd"] = ema(C, 12) - ema(C, 26)
        R["macds"] = ema(R["macd"], 9)
        # Stoch RSI 3,3,14,14
        rh, rl = _roll(R["rsi"], 14, np.max), _roll(R["rsi"], 14, np.min)
        R["srk"] = sma(100 * (R["rsi"] - rl) / (rh - rl), 3)
        R["srd"] = sma(R["srk"], 3)
        # Williams %R 14
        R["wr"] = -100 * (hh - C) / (hh - ll)
        # Bull Bear Power (13)
        e13 = ema(C, 13)
        R["bbp"] = (H - e13) + (L - e13)
        R["e13"] = e13
        # Ultimate oscillator 7,14,28
        bp = C - np.fmin(L, Cp)
        tr2 = np.fmax(H, Cp) - np.fmin(L, Cp)
        a7, a14, a28 = rsum(bp, 7) / rsum(tr2, 7), rsum(bp, 14) / rsum(tr2, 14), rsum(bp, 28) / rsum(tr2, 28)
        R["uo"] = 100 * (4 * a7 + 2 * a14 + a28) / 7
        # Ichimoku 9,26,52,26
        conv = (_roll(H, 9, np.max) + _roll(L, 9, np.min)) / 2
        base = (_roll(H, 26, np.max) + _roll(L, 26, np.min)) / 2
        R["ichc"], R["ichb"] = conv, base
        R["ichA"] = shift((conv + base) / 2, 25)            # lead lines plotted 26 bars ahead -> today's value
        R["ichB"] = shift((_roll(H, 52, np.max) + _roll(L, 52, np.min)) / 2, 25)
        # VWMA 20, Hull MA 9
        R["vwma"] = rsum(C * V, 20) / rsum(V, 20)
        R["hma"] = wma(2 * wma(C, 4) - wma(C, 9), 3)
        # Bollinger 20,2
        sd = _roll(C, 20, np.std)
        R["bbu"], R["bbl"] = R["sma20"] + 2 * sd, R["sma20"] - 2 * sd
        del R["rsi7"]
        return R


def _last(X, k=1):
    return X[:, -k]


def votes(R, C):
    """TradingView's documented rating votes (+1 buy, -1 sell, 0 neutral, NaN when not computable)."""
    with np.errstate(all="ignore"):
        c = _last(C)
        ma_votes = []
        for k in ("sma10", "sma20", "sma30", "sma50", "sma100", "sma200", "ema10", "ema20", "ema30", "ema50",
                  "ema100", "ema200", "vwma", "hma"):
            m = _last(R[k])
            ma_votes.append(np.where(np.isnan(m) | np.isnan(c), np.nan, np.sign(c - m)))
        # Ichimoku: buy when base < price, conversion crosses price upward, lead1 > price and lead1 > lead2 (and mirror)
        cb, cc, cc1, c1 = _last(R["ichb"]), _last(R["ichc"]), _last(R["ichc"], 2), _last(C, 2)
        la, lb = _last(R["ichA"]), _last(R["ichB"])
        ib = (cb < c) & (cc > c) & (cc1 <= c1) & (la > c) & (la > lb)
        is_ = (cb > c) & (cc < c) & (cc1 >= c1) & (la < c) & (la < lb)
        ich = np.where(np.isnan(cb) | np.isnan(la) | np.isnan(lb), np.nan, np.where(ib, 1.0, np.where(is_, -1.0, 0.0)))
        ma_votes.append(ich)

        def rising(k):
            return _last(R[k]) > _last(R[k], 2)

        def falling(k):
            return _last(R[k]) < _last(R[k], 2)

        def vote(buy, sell, *keys):
            nan = np.zeros(c.shape, bool)
            for k in keys:
                nan |= np.isnan(_last(R[k])) | np.isnan(_last(R[k], 2))
            return np.where(nan, np.nan, np.where(buy, 1.0, np.where(sell, -1.0, 0.0)))

        rsi, stk, sdd, cci, adx = (_last(R[k]) for k in ("rsi", "stk", "std", "cci", "adx"))
        pdi, mdi, ao, ao1, ao2 = _last(R["pdi"]), _last(R["mdi"]), _last(R["ao"]), _last(R["ao"], 2), _last(R["ao"], 3)
        osc = [
            vote((rsi < 30) & rising("rsi"), (rsi > 70) & falling("rsi"), "rsi"),
            vote((stk < 20) & (sdd < 20) & (stk > sdd), (stk > 80) & (sdd > 80) & (stk < sdd), "stk", "std"),
            vote((cci < -100) & rising("cci"), (cci > 100) & falling("cci"), "cci"),
            vote((adx > 20) & (pdi > mdi) & rising("adx"), (adx > 20) & (pdi < mdi) & rising("adx"), "adx", "pdi", "mdi"),
            vote(((ao > 0) & (ao1 < ao2) & (ao > ao1)) | ((ao > 0) & (ao1 <= 0)),
                 ((ao < 0) & (ao1 > ao2) & (ao < ao1)) | ((ao < 0) & (ao1 >= 0)), "ao"),
            vote(rising("mom"), falling("mom"), "mom"),
            vote(_last(R["macd"]) > _last(R["macds"]), _last(R["macd"]) < _last(R["macds"]), "macd", "macds"),
            vote((c < _last(R["e13"])) & (_last(R["srk"]) < 20) & (_last(R["srd"]) < 20) & (_last(R["srk"]) > _last(R["srd"])),
                 (c > _last(R["e13"])) & (_last(R["srk"]) > 80) & (_last(R["srd"]) > 80) & (_last(R["srk"]) < _last(R["srd"])),
                 "srk", "srd"),
            vote((_last(R["wr"]) < -80) & rising("wr"), (_last(R["wr"]) > -20) & falling("wr"), "wr"),
            vote((c > _last(R["e13"])) & (_last(R["bbp"]) < 0) & rising("bbp"),
                 (c < _last(R["e13"])) & (_last(R["bbp"]) > 0) & falling("bbp"), "bbp"),
            vote(_last(R["uo"]) > 70, _last(R["uo"]) < 30, "uo"),
        ]
        ma = np.vstack(ma_votes)
        os_ = np.vstack(osc)
        r_ma = np.nanmean(ma, axis=0)
        r_os = np.nanmean(os_, axis=0)
        r_all = np.where(np.isnan(r_ma) | np.isnan(r_os), np.nan, (r_ma + r_os) / 2)
        return r_ma, r_os, r_all


def _perf_from(t, c, price, days=None, months=None, ytd=False):
    """% change of `price` vs the last close on or before the reference date."""
    if price is None or not len(t):
        return None
    now = now_ist()
    if ytd:
        ref = dt.datetime(now.year, 1, 1, tzinfo=IST).timestamp() - 1
    elif months:
        y, m = now.year, now.month - months
        while m <= 0:
            m += 12
            y -= 1
        day = min(now.day, calendar.monthrange(y, m)[1])
        ref = now.replace(year=y, month=m, day=day).timestamp()
    else:
        ref = now.timestamp() - days * 86400
    i = int(np.searchsorted(t, ref, side="right")) - 1
    if i < 0:
        return None
    if months and t[0] > ref - 40 * 86400 and i == 0:
        return None
    base = c[i]
    return None if not base else float((price / base - 1) * 100)


def _forming(row):
    """Today's bar from the live quote, only when the stock traded today."""
    from .screener import traded_today
    if not row.get("p") or not row.get("o") or not row.get("hi") or not row.get("lo"):
        return None
    if not traded_today({"trade_time": row.get("tt")}):
        return None
    t0 = int(now_ist().replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
    return [t0, row["o"], row["hi"], row["lo"], row["p"], row.get("v") or 0.0]


def compute_tech(force=False):
    """Recompute every technical column for all symbols with bars (vectorised; well under a second)."""
    with _LOCK:
        if not force and time.time() - _TECH_AT["t"] < 8:
            return
        _TECH_AT["t"] = time.time()
        syms = [s for s in ROWS if s in _BARS and len(_BARS[s]["c"]) >= 2]
        rows = {s: dict(ROWS[s]) for s in syms}
    if not syms:
        return
    JOBS["tech"].update(running=True, total=len(syms), done=0)
    cols = {k: [] for k in "ohlcv"}
    tcols = []
    for s in syms:
        b, r = _BARS[s], rows[s]
        f = _forming(r)
        arrs = [b["t"], b["o"], b["h"], b["l"], b["c"], b["v"]]
        if f is not None and (not len(b["t"]) or b["t"][-1] < f[0]):
            arrs = [np.append(a, x) for a, x in zip(arrs, f)]
        tcols.append(arrs[0])
        for k, a in zip("ohlcv", arrs[1:]):
            cols[k].append(a)
    O, H, L, C, V = (stack(cols[k]) for k in "ohlcv")
    R = indicators(O, H, L, C, V)
    r_ma, r_os, r_all = votes(R, C)
    lastf = lambda k: _last(R[k])
    out_keys = ["sma5", "sma10", "sma20", "sma30", "sma50", "sma100", "sma200", "ema5", "ema10", "ema20", "ema30", "ema50",
                "ema100", "ema200", "rsi", "stk", "std", "cci", "adx", "pdi", "mdi", "ao", "mom", "macd", "macds", "srk", "srd",
                "wr", "bbp", "uo", "ichb", "ichc", "vwma", "hma", "atr", "bbu", "bbl"]
    vals = {k: lastf(k) for k in out_keys}
    prev = {k: _last(R[k], 2) for k in ("sma20", "sma50", "sma200", "ema20", "ema50", "ema200", "bbu", "bbl")}
    for i, s in enumerate(syms):
        r, b = rows[s], _BARS[s]
        t, c, h, l, v = tcols[i], C[i][~np.isnan(C[i])], H[i][~np.isnan(H[i])], L[i][~np.isnan(L[i])], V[i][~np.isnan(V[i])]
        price = r.get("p") or (float(c[-1]) if len(c) else None)
        f = {}
        for k in out_keys:
            x = vals[k][i]
            f["t_" + k] = None if np.isnan(x) else float(x)
        for k, a in prev.items():
            x = a[i]
            f["tp_" + k] = None if np.isnan(x) else float(x)
        f["t_pclose"] = float(c[-2]) if len(c) >= 2 else None
        for nm, x in (("r_ma", r_ma[i]), ("r_os", r_os[i]), ("r_all", r_all[i])):
            f[nm] = None if np.isnan(x) else round(float(x), 4)
        full = np.concatenate([b["t"], t[len(b["t"]):]]) if len(t) > len(b["t"]) else b["t"]
        cl_all = np.concatenate([b["c"], [price]]) if len(t) > len(b["t"]) else b["c"]
        f["pw"] = _perf_from(full, cl_all, price, days=7)
        f["p1m"] = _perf_from(full, cl_all, price, months=1)
        f["p3m"] = _perf_from(full, cl_all, price, months=3)
        f["p6m"] = _perf_from(full, cl_all, price, months=6)
        f["pytd"] = _perf_from(full, cl_all, price, ytd=True)
        f["p1y"] = _perf_from(full, cl_all, price, months=12)
        mt, mc = b["mt"] + 30 * 86400, b["mc"]      # monthly bar -> roughly its closing date
        if len(mt):
            f["p5y"] = _perf_from(mt, mc, price, months=60)
            f["p10y"] = _perf_from(mt, mc, price, months=120)
            f["pall"] = (price / mc[0] - 1) * 100 if price and mc[0] else None
        # volatility: mean daily range % (high-low)/low over the period; relative volume vs 10-day average
        rng = (h - l) / l * 100 if len(l) else np.array([])
        f["vold"] = float(rng[-1]) if len(rng) else None
        f["volw"] = float(np.mean(rng[-5:])) if len(rng) >= 5 else None
        f["volm"] = float(np.mean(rng[-21:])) if len(rng) >= 21 else None
        has_today = len(t) > len(b["t"])
        hist_v = b["v"]
        if len(hist_v) >= 10:
            for n, key in ((10, "av10"), (30, "av30"), (60, "av60"), (90, "av90")):
                if len(hist_v) >= n:
                    f[key] = float(np.mean(hist_v[-n:]))
            f["rvol"] = (r.get("v") / f["av10"]) if has_today and r.get("v") is not None and f["av10"] else None
        hc = b["h"][-251:] if len(b["h"]) else np.array([])
        lc_ = b["l"][-251:] if len(b["l"]) else np.array([])
        if len(hc) >= 200:
            f["h52"] = float(max(hc.max(), r.get("hi") or 0)) if has_today else float(hc.max())
            f["l52"] = float(min(lc_.min(), r.get("lo") or 1e18)) if has_today else float(lc_.min())
        f["tsrc"] = b["src"]
        f["tbars"] = int(len(c))
        _put(s, **f)
    JOBS["tech"].update(running=False, done=len(syms), t=time.time())


# ---------------------------------------------------------------- public API
def kick(prov, want_tech=True, force_quotes=False):
    """Start whatever is stale (only called while someone has the screener open)."""
    ensure_rows()
    now = time.time()
    if now - _FUND_AT["t"] > FUND_TTL and not JOBS["fund"]["running"]:
        _start("fund", _fund_job(), len(ROWS))
    if prov is not None and (force_quotes or now - _QUOTE_AT["t"] > QUOTE_TTL) and not JOBS["quotes"]["running"]:
        _start("quotes", _quotes_job(prov), len(ROWS))
    if not JOBS["fund"]["running"] and _FUND_AT["t"]:
        if not JOBS["deep"]["running"] and any(now - _DEEP_AT.get(s, 0) > FUND_TTL for s in ROWS
                                               if ROWS[s].get("qtype") == "EQUITY"):
            if now - JOBS["deep"]["t"] > 600 or not JOBS["deep"]["t"]:
                _start("deep", _deep_job(), 0)
        if want_tech and not JOBS["bars"]["running"] and (now - JOBS["bars"]["t"] > 600 or not JOBS["bars"]["t"]):
            if _bars_todo():
                _start("bars", _bars_job(), 0)
    if _QUOTE_AT["t"] > _TECH_AT["t"] and not JOBS["bars"]["running"]:
        threading.Thread(target=compute_tech, daemon=True, name="screener-tech").start()


def snapshot(since=0):
    """Rows changed after version `since` (all rows when since=0), plus job status."""
    ensure_rows()
    with _LOCK:
        v = VER["v"]
        if since:
            rows = []
            for s in ROWS:
                if _ROWV.get(s, 0) > since:
                    r = ROWS[s]
                    d = {"s": s}
                    for k, ver in _FV.get(s, {}).items():
                        if ver > since:
                            d[k] = r.get(k)          # None = the field is gone
                    rows.append(d)
        else:
            rows = [dict(r) for r in ROWS.values()]
    return {"v": v, "full": not since, "rows": rows, "total": len(ROWS), "jobs": status(), "asof": time.time()}


def status():
    out = {}
    for k, j in JOBS.items():
        out[k] = {x: j[x] for x in ("running", "done", "total", "t", "error")}
    out["quotes"]["asof"] = _QUOTE_AT["t"]
    out["fund"]["asof"] = _FUND_AT["t"]
    out["bars"]["cached"] = len(_BARS)
    out["deep"]["cached"] = len(_DEEP_AT)
    return out

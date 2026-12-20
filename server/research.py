"""Company research report for one NSE stock, built live from free public sources on request.

Sources (each section says which one it used and when):
  * NSE website JSON (cookie from the home page + browser User-Agent):
      GetQuoteApi getSymbolData   -> sector / industry, market cap, PE, sector PE, 52-week range, listing date
      top-corp-info               -> last 5 quarterly results as filed, shareholding pattern, dividends, board meetings
  * Yahoo Finance (cookie + crumb): quoteSummary (business description, ratios, analyst targets),
      fundamentals-timeseries (4 years of annual figures), chart (monthly prices for the PE history), v7 quote (peers)
  * Angel One daily candles through the existing history provider -> all technicals and pivots.

Rules: nothing is invented. A number that a source did not give is None and shows as "—". Lines in
"what it does not do" appear only when a source states it. No AI / LLM calls anywhere.
Reports are cached in memory for at most 10 minutes per stock so repeated opens do not hammer the sources.
Scoring formulas: docs/RESEARCH_SCORE.md (keep both in sync).
"""
import concurrent.futures as cf
import datetime as dt
import gzip
import http.cookiejar
import io
import json
import math
import re
import statistics
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import numpy as np

from . import ta, universe
from .providers.angel import instruments as I

TTL = 600
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
BROWSER_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/124.0 Safari/537.36")
NOTE = "Rule-based model output from public data, not investment advice."

_CACHE = {}
_KEY_LOCKS = {}
_LOCK = threading.Lock()


class SourceError(Exception):
    pass


# ============================================================== source clients
def _read(resp):
    raw = resp.read()
    if resp.headers.get("Content-Encoding", "") == "gzip" or raw[:2] == b"\x1f\x8b":
        raw = gzip.GzipFile(fileobj=io.BytesIO(raw)).read()
    return raw.decode("utf-8", "replace")


class _NSE:
    """nseindia.com wants the cookies its home page sets, a browser User-Agent and a Referer."""
    BASE = "https://www.nseindia.com"

    def __init__(self):
        self.op, self.t, self.last = None, 0, 0
        self.lock = threading.Lock()

    def _prepare(self):
        jar = http.cookiejar.CookieJar()
        op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
        op.addheaders = [("User-Agent", BROWSER_UA), ("Accept-Language", "en-US,en;q=0.9"), ("Accept-Encoding", "gzip"),
                         ("Referer", self.BASE + "/")]
        try:
            with op.open(urllib.request.Request(self.BASE + "/", headers={"Accept": "text/html"}), timeout=15) as r:
                r.read(2048)
        except Exception:
            pass
        self.op, self.t = op, time.time()

    def json(self, path):
        for attempt in range(2):
            with self.lock:
                if self.op is None or time.time() - self.t > 300 or attempt:
                    self._prepare()
                gap = 0.3 - (time.time() - self.last)          # be gentle: at most ~3 requests a second
                if gap > 0:
                    time.sleep(gap)
                self.last = time.time()
                op = self.op
            try:
                req = urllib.request.Request(self.BASE + path, headers={"Accept": "application/json, text/plain, */*"})
                with op.open(req, timeout=20) as r:
                    return json.loads(_read(r))
            except urllib.error.HTTPError as e:
                if e.code in (401, 403) and not attempt:
                    continue
                raise SourceError(f"NSE answered HTTP {e.code}")
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                raise SourceError(f"NSE unreachable ({getattr(e, 'reason', e)})")
            except ValueError:
                raise SourceError("NSE sent something that is not JSON (blocked?)")
        raise SourceError("NSE refused the request")


class _Yahoo:
    """Yahoo Finance needs a cookie (fc.yahoo.com) and a crumb for quoteSummary / v7 quote. It 429s full Chrome UAs."""
    HOST = "https://query2.finance.yahoo.com"

    def __init__(self):
        self.op, self.crumb, self.t = None, None, 0
        self.lock = threading.Lock()

    def _prepare(self):
        jar = http.cookiejar.CookieJar()
        op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
        op.addheaders = [("User-Agent", "Mozilla/5.0")]
        try:
            op.open("https://fc.yahoo.com", timeout=15).read()
        except Exception:
            pass                                                # 404 is normal; it still sets the cookie
        try:
            crumb = op.open(self.HOST + "/v1/test/getcrumb", timeout=15).read().decode().strip()
        except urllib.error.HTTPError as e:
            raise SourceError("Yahoo Finance is rate-limiting (HTTP %s); try again in a few minutes" % e.code)
        except Exception as e:
            raise SourceError(f"Yahoo Finance unreachable ({e})")
        if not crumb or "<" in crumb:
            raise SourceError("Yahoo Finance did not issue a session crumb")
        self.op, self.crumb, self.t = op, crumb, time.time()

    def get(self, path, crumb=True):
        for attempt in range(2):
            with self.lock:
                if crumb and (self.op is None or time.time() - self.t > 1800 or attempt):
                    self._prepare()
                op = self.op or urllib.request.build_opener()
                c = self.crumb
            url = self.HOST + path + ((("&" if "?" in path else "?") + "crumb=" + urllib.parse.quote(c)) if crumb else "")
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
                with op.open(req, timeout=20) as r:
                    return json.loads(_read(r))
            except urllib.error.HTTPError as e:
                if e.code == 401 and crumb and not attempt:
                    continue
                if e.code == 404:
                    raise SourceError("Yahoo Finance has no data for this symbol")
                raise SourceError(f"Yahoo Finance answered HTTP {e.code}")
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                raise SourceError(f"Yahoo Finance unreachable ({getattr(e, 'reason', e)})")
        raise SourceError("Yahoo Finance refused the request")


NSE = _NSE()
YAHOO = _Yahoo()
TS_TYPES = ["annualTotalRevenue", "annualNetIncome", "annualOperatingCashFlow", "annualFreeCashFlow", "annualTotalDebt",
            "annualStockholdersEquity", "annualEBIT", "annualDilutedEPS", "annualTotalAssets", "annualCurrentLiabilities",
            "annualCashAndCashEquivalents", "annualInterestExpense"]
SUMMARY_MODULES = "assetProfile,financialData,defaultKeyStatistics,summaryDetail,recommendationTrend"


def fetch_nse_symbol(sym):
    return NSE.json("/api/NextApi/apiClient/GetQuoteApi?functionName=getSymbolData&marketType=N&series=EQ&symbol=" + urllib.parse.quote(sym))


def fetch_nse_corp(sym):
    return NSE.json("/api/top-corp-info?symbol=%s&market=equities" % urllib.parse.quote(sym))


def fetch_y_summary(ysym):
    return YAHOO.get(f"/v10/finance/quoteSummary/{urllib.parse.quote(ysym)}?modules={SUMMARY_MODULES}")


def fetch_y_ts(ysym):
    now = int(time.time())
    return YAHOO.get(f"/ws/fundamentals-timeseries/v1/finance/timeseries/{urllib.parse.quote(ysym)}?symbol={urllib.parse.quote(ysym)}"
                     f"&type={','.join(TS_TYPES)}&period1={now - 7 * 365 * 86400}&period2={now}", crumb=False)


def fetch_y_chart(ysym):
    return YAHOO.get(f"/v8/finance/chart/{urllib.parse.quote(ysym)}?range=6y&interval=1mo", crumb=False)


def fetch_y_quotes(ysyms):
    return YAHOO.get("/v7/finance/quote?symbols=" + urllib.parse.quote(",".join(ysyms)))


# ============================================================== small helpers
def num(v):
    if isinstance(v, dict):
        v = v.get("raw")
    if v in (None, "", "-", "NA", "null"):
        return None
    try:
        f = float(str(v).replace(",", "").strip())
    except ValueError:
        return None
    return f if math.isfinite(f) else None


def _r(v, d=1):
    return None if v is None else round(v, d)


def _pct(a, b):
    if a is None or b in (None, 0):
        return None
    return (a / b - 1) * 100 if b > 0 else None


def cagr(first, last, years):
    if first is None or last is None or years <= 0 or first <= 0 or last <= 0:
        return None
    return ((last / first) ** (1 / years) - 1) * 100


def group_in(n):
    """Indian digit grouping: 1234567 -> 12,34,567."""
    s = str(int(round(abs(n))))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        head = re.sub(r"(\d)(?=(\d\d)+$)", r"\1,", head)
        s = head + "," + tail
    return ("-" if n < 0 else "") + s


def fmt_cr(rupees):
    """₹ amount (in rupees) -> '₹1,23,456 cr' (crore = 10 million)."""
    if rupees is None:
        return "—"
    c = rupees / 1e7
    sign = "−" if c < 0 else ""
    if abs(c) < 100:
        return f"{sign}₹{abs(c):,.1f} cr"
    return f"{sign}₹{group_in(abs(c))} cr"


def fmt_pct(v, d=1, sign=False):
    if v is None:
        return "—"
    return f"{'+' if sign and v > 0 else ''}{v:.{d}f}%"


def fmt_x(v, d=1):
    return "—" if v is None else f"{v:.{d}f}"


def fmt_rs(v, d=2):
    if v is None:
        return "—"
    return f"₹{v:,.{d}f}"


def fy_label(date_str):
    d = dt.date.fromisoformat(date_str[:10])
    return f"FY{(d.year if d.month <= 3 else d.year + 1) % 100:02d}"


def _date(s, fmts=("%d %b %Y", "%d-%b-%Y", "%d-%b-%Y %H:%M:%S", "%Y-%m-%d")):
    s = (s or "").strip()
    for f in fmts:
        try:
            return dt.datetime.strptime(s, f).date()
        except ValueError:
            continue
    return None


def band(x, steps):
    """Points for x from [(threshold, points), ...] sorted high -> low: first threshold x reaches."""
    if x is None:
        return None
    for t, p in steps:
        if x >= t:
            return p
    return 0


def band_low(x, steps):
    """Like band() but lower is better: [(limit, points), ...] sorted low -> high: first limit x stays under."""
    if x is None:
        return None
    for t, p in steps:
        if x <= t:
            return p
    return 0


# ============================================================== parsers (pure; tested with recorded fixtures)
def parse_nse_symbol(doc):
    eq = ((doc or {}).get("equityResponse") or [None])[0] or {}
    md, ti, pi, si = eq.get("metaData") or {}, eq.get("tradeInfo") or {}, eq.get("priceInfo") or {}, eq.get("secInfo") or {}
    if not md:
        raise SourceError("NSE quote API returned nothing for this symbol")
    return {
        "name": md.get("companyName"), "isin": md.get("isinCode"),
        "price": num(md.get("closePrice")) or num(ti.get("lastPrice")) or num(md.get("lastPrice")),
        "prev_close": num(md.get("previousClose")),
        "macro": (si.get("macro") or "").strip() or None, "sector": (si.get("sector") or "").strip() or None,
        "industry": (si.get("industryInfo") or "").strip() or None, "basic_industry": (si.get("basicIndustry") or "").strip() or None,
        "pe": num(si.get("pdSymbolPe")), "sector_pe": num(si.get("pdSectorPe")), "sector_index": (si.get("pdSectorInd") or "").strip() or None,
        "mcap": num(ti.get("totalMarketCap")), "ffmc": num(ti.get("ffmc")), "shares": num(ti.get("issuedSize")),
        "face_value": num(ti.get("faceValue")), "delivery_pct": num(ti.get("deliveryToTradedQuantity")),
        "year_high": num(pi.get("yearHigh")), "year_low": num(pi.get("yearLow")),
        "listed": (si.get("listingDate") or "")[:11].strip() or None, "indices": [x.strip() for x in si.get("indexList") or []],
        "updated": eq.get("lastUpdateTime"),
    }


UNITS = [(1e5, "lakh"), (1e7, "crore"), (1e3, "thousand"), (1e6, "million"), (1.0, "rupees")]


def detect_unit(profit, eps, shares):
    """Filings use different units. Net profit / EPS = number of shares; pick the unit that makes it match NSE's
    issued share count (within 1.5x). Default lakh (most filers) when the check is not possible."""
    if profit and eps and shares and abs(eps) > 0.01:
        best = min(UNITS, key=lambda u: abs(math.log(abs(profit * u[0] / eps) / shares)))
        if abs(math.log(abs(profit * best[0] / eps) / shares)) < math.log(1.5):
            return best[0], True
    return 1e5, False


def parse_nse_corp(doc, shares=None):
    """top-corp-info -> quarters (newest first, in rupees), shareholding, dividends, board meetings."""
    doc = doc or {}
    rows, seen = [], set()
    for r in ((doc.get("financial_results") or {}).get("data") or []):
        d = _date(r.get("to_date"))
        if not d or (d, r.get("consolidated")) in seen:
            continue
        seen.add((d, r.get("consolidated")))
        rows.append({"date": d, "income": num(r.get("income")), "pbt": num(r.get("reProLossBefTax")),
                     "profit": num(r.get("proLossAftTax")), "eps": num(r.get("reDilEPS")),
                     "basis": "Consolidated" if str(r.get("consolidated", "")).lower().startswith("cons") else "Standalone",
                     "audited": r.get("audited"), "filed": r.get("re_broadcast_timestamp")})
    rows.sort(key=lambda x: x["date"], reverse=True)
    unit, checked = 1e5, False
    for r in rows:
        if r["profit"] and r["eps"]:
            unit, checked = detect_unit(r["profit"], r["eps"], shares)
            break
    quarters = []
    for i, r in enumerate(rows):
        inc = r["income"] * unit if r["income"] is not None else None
        prof = r["profit"] * unit if r["profit"] is not None else None
        prev = rows[i + 1] if i + 1 < len(rows) else None
        yoy = next((x for x in rows[i + 1:] if abs((r["date"] - x["date"]).days - 365) <= 20), None)
        q = {"period": r["date"].isoformat(), "income": inc, "profit": prof, "eps": r["eps"], "basis": r["basis"],
             "audited": r["audited"], "filed": r["filed"],
             "margin": _r(prof / inc * 100) if inc and prof is not None else None,
             "income_qoq": _r(_pct(r["income"], prev["income"])) if prev else None,
             "profit_qoq": _r(_pct(r["profit"], prev["profit"])) if prev else None,
             "income_yoy": _r(_pct(r["income"], yoy["income"])) if yoy else None,
             "profit_yoy": _r(_pct(r["profit"], yoy["profit"])) if yoy else None}
        quarters.append(q)
    shp = []
    for date, items in ((doc.get("shareholdings_patterns") or {}).get("data") or {}).items():
        d = _date(date)
        vals = {}
        for it in items:
            for k, v in it.items():
                vals[k.strip()] = num(v)
        if d:
            shp.append({"date": d.isoformat(), "promoter": vals.get("Promoter & Promoter Group"), "public": vals.get("Public"),
                        "trusts": vals.get("Shares held by Employee Trusts")})
    shp.sort(key=lambda x: x["date"])
    acts = (doc.get("corporate_actions") or {}).get("data")
    divs = []
    for a in acts or []:
        p = a.get("purpose") or ""
        d = _date(a.get("exdate"))
        if d and "dividend" in p.lower():
            amt = sum(float(x) for x in re.findall(r"Rs\.?\s*([\d.]+)", p) if x.replace(".", "", 1).isdigit())
            divs.append({"date": d.isoformat(), "purpose": p.strip(), "amount": amt or None})
    meets = [{"date": (_date(m.get("meetingdate")) or dt.date.min).isoformat(), "purpose": (m.get("purpose") or "").strip()}
             for m in (doc.get("borad_meeting") or doc.get("board_meeting") or {}).get("data") or []]
    return {"quarters": quarters, "unit": unit, "unit_checked": checked, "shareholding": shp,
            "actions_known": acts is not None, "actions": acts or [], "dividends": divs, "meetings": meets}


def parse_y_summary(doc):
    res = (((doc or {}).get("quoteSummary") or {}).get("result") or [None])[0]
    if not res:
        raise SourceError("Yahoo Finance returned no company summary")
    flat = {}
    for mod in ("financialData", "defaultKeyStatistics", "summaryDetail"):
        for k, v in (res.get(mod) or {}).items():
            if k not in flat or flat[k] is None:
                flat[k] = num(v) if isinstance(v, (dict, int, float)) or (isinstance(v, str) and re.fullmatch(r"-?[\d.]+", v)) else v
    prof = res.get("assetProfile") or {}
    trend = ((res.get("recommendationTrend") or {}).get("trend") or [{}])[0]
    return {"m": flat, "profile": {"summary": prof.get("longBusinessSummary"), "sector": prof.get("sector"),
                                   "industry": prof.get("industry"), "website": prof.get("website"),
                                   "employees": prof.get("fullTimeEmployees"), "city": prof.get("city")},
            "reco": {k: trend.get(k) for k in ("strongBuy", "buy", "hold", "sell", "strongSell")} if trend else {}}


def parse_y_ts(doc):
    out = {}
    for x in (((doc or {}).get("timeseries") or {}).get("result") or []):
        t = ((x.get("meta") or {}).get("type") or [None])[0]
        if not t:
            continue
        pts = [(v["asOfDate"], num(v.get("reportedValue"))) for v in (x.get(t) or []) if v and v.get("asOfDate")]
        out[t] = sorted([p for p in pts if p[1] is not None])
    return out


def parse_y_chart(doc):
    r = (((doc or {}).get("chart") or {}).get("result") or [None])[0]
    if not r:
        return []
    ts, cl = r.get("timestamp") or [], ((r.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []
    return [(dt.datetime.fromtimestamp(t, IST).date(), c) for t, c in zip(ts, cl) if c]


# ============================================================== company type
def company_kind(nse, yprof):
    """'bank' / 'lender' (NBFC, housing finance) / 'insurer' / 'company'. Lenders get lender-appropriate metrics."""
    words = " ".join(filter(None, [nse.get("industry"), nse.get("basic_industry"), (yprof or {}).get("industry")])).lower()
    if any(w in words for w in ("non banking financial", "housing finance", "credit services", "mortgage finance", "microfinance",
                                "financial institution")):
        return "lender"
    if re.search(r"\bbanks?\b", words) and "investment bank" not in words:
        return "bank"
    if "insurance" in words:
        return "insurer"
    return "company"


def cap_category(indices):
    s = set(i.upper() for i in indices or [])
    if "NIFTY 100" in s or "NIFTY 50" in s:
        return "Large cap"
    if "NIFTY MIDCAP 150" in s:
        return "Mid cap"
    if s & {"NIFTY SMALLCAP 250", "NIFTY MICROCAP 250", "NIFTY TOTAL MARKET", "NIFTY 500"}:
        return "Small cap"
    return None


# ============================================================== financial metrics
def financial_metrics(nse, corp, ys, ts, kind):
    m = (ys or {}).get("m") or {}
    ts = ts or {}
    fin = kind in ("bank", "lender", "insurer")

    def series(t):
        return [(d, v) for d, v in ts.get(t, [])]

    rev, ni = series("annualTotalRevenue"), series("annualNetIncome")
    eq, debt = dict(series("annualStockholdersEquity")), dict(series("annualTotalDebt"))
    ebit, assets, cl = dict(series("annualEBIT")), dict(series("annualTotalAssets")), dict(series("annualCurrentLiabilities"))
    fcf, ocf, intexp = dict(series("annualFreeCashFlow")), dict(series("annualOperatingCashFlow")), dict(series("annualInterestExpense"))
    out = {"kind": kind}
    out["revenue_ttm"] = m.get("totalRevenue")
    out["profit_ttm"] = m.get("netIncomeToCommon")
    out["net_margin"] = _r(m["profitMargins"] * 100) if m.get("profitMargins") is not None else None
    out["op_margin"] = _r(m["operatingMargins"] * 100) if m.get("operatingMargins") is not None and not fin else None
    out["rev_growth_q"] = _r(m["revenueGrowth"] * 100) if m.get("revenueGrowth") is not None else None
    out["profit_growth_q"] = _r(m["earningsGrowth"] * 100) if m.get("earningsGrowth") is not None else None
    years = lambda s: (dt.date.fromisoformat(s[-1][0]) - dt.date.fromisoformat(s[0][0])).days / 365.25 if len(s) >= 2 else 0
    s3r, s3n = rev[-4:], ni[-4:]
    out["rev_cagr3"] = _r(cagr(s3r[0][1], s3r[-1][1], years(s3r))) if len(s3r) >= 3 else None
    out["profit_cagr3"] = _r(cagr(s3n[0][1], s3n[-1][1], years(s3n))) if len(s3n) >= 3 else None
    out["rev_cagr_years"] = round(years(s3r)) if len(s3r) >= 3 else None
    roes = [v / eq[d] * 100 for d, v in ni[-3:] if eq.get(d)]
    out["roe"] = _r(m["returnOnEquity"] * 100) if m.get("returnOnEquity") is not None else (_r(roes[-1]) if roes else None)
    out["roe_avg3"] = _r(sum(roes) / len(roes)) if roes else None
    out["roa"] = _r(m["returnOnAssets"] * 100) if m.get("returnOnAssets") is not None else None
    last = ni[-1][0] if ni else None
    if not fin and last and ebit.get(last) and assets.get(last) and cl.get(last) and assets[last] - cl[last] > 0:
        out["roce"] = _r(ebit[last] / (assets[last] - cl[last]) * 100)
    else:
        out["roce"] = None
    out["debt"] = None if fin else (m["totalDebt"] if m.get("totalDebt") is not None else (debt.get(last) if last else None))
    out["cash"] = m.get("totalCash")
    out["de"] = None if fin else (_r(m["debtToEquity"] / 100, 2) if m.get("debtToEquity") is not None else
                                  (_r(debt[last] / eq[last], 2) if last and debt.get(last) is not None and eq.get(last) else None))
    out["interest_cover"] = None if fin or not last or not ebit.get(last) or not intexp.get(last) else _r(ebit[last] / intexp[last])
    out["current_ratio"] = None if fin else m.get("currentRatio")
    out["ocf_ttm"] = None if fin else m.get("operatingCashflow")
    out["fcf_ttm"] = None if fin else m.get("freeCashflow")
    out["fcf_positive_years"] = None if fin or not fcf else sum(1 for v in list(fcf.values())[-4:] if v > 0)
    out["fcf_years"] = None if fin or not fcf else len(list(fcf.values())[-4:])
    out["eps_ttm"] = m.get("trailingEps")
    if nse.get("price") and nse.get("pe"):
        out["eps_ttm"] = _r(nse["price"] / nse["pe"], 2)          # consistent with NSE's own PE
    out["eps_fwd"] = m.get("forwardEps")
    out["pe"], out["sector_pe"] = nse.get("pe"), nse.get("sector_pe")
    out["pb"] = m.get("priceToBook")
    out["book_value"] = m.get("bookValue")
    out["div_yield"] = _r(m["dividendYield"] * 100, 2) if m.get("dividendYield") is not None else None
    out["payout"] = _r(m["payoutRatio"] * 100) if m.get("payoutRatio") is not None else None
    eqs = [v for d, v in sorted(eq.items())][-4:]
    out["book_cagr3"] = _r(cagr(eqs[0], eqs[-1], len(eqs) - 1)) if len(eqs) >= 3 else None
    out["profitable_years"] = sum(1 for d, v in ni[-4:] if v > 0) if ni else None
    out["profit_years_n"] = len(ni[-4:])
    out["loss_quarters"] = sum(1 for q in (corp or {}).get("quarters", [])[:5] if q["profit"] is not None and q["profit"] < 0) if corp and corp.get("quarters") else None
    divs = (corp or {}).get("dividends") or []
    cut = (dt.date.today() - dt.timedelta(days=365)).isoformat()
    out["div_12m"] = _r(sum(d["amount"] or 0 for d in divs if d["date"] >= cut), 2) if corp and corp.get("actions_known") else None
    out["annual"] = [{"year": fy_label(d), "date": d, "revenue": v, "profit": dict(ni).get(d), "ocf": ocf.get(d), "fcf": fcf.get(d),
                      "debt": debt.get(d), "equity": eq.get(d)} for d, v in rev[-4:]]
    out["eps_annual"] = series("annualDilutedEPS")
    return out


# ============================================================== technicals
def pivots(h, l, c):
    r = h - l
    p = (h + l + c) / 3
    return {
        "classic": {"R3": h + 2 * (p - l), "R2": p + r, "R1": 2 * p - l, "P": p, "S1": 2 * p - h, "S2": p - r, "S3": l - 2 * (h - p)},
        "fibonacci": {"R3": p + r, "R2": p + 0.618 * r, "R1": p + 0.382 * r, "P": p, "S1": p - 0.382 * r, "S2": p - 0.618 * r, "S3": p - r},
        "camarilla": {"R4": c + r * 1.1 / 2, "R3": c + r * 1.1 / 4, "R2": c + r * 1.1 / 6, "R1": c + r * 1.1 / 12, "P": p,
                      "S1": c - r * 1.1 / 12, "S2": c - r * 1.1 / 6, "S3": c - r * 1.1 / 4, "S4": c - r * 1.1 / 2},
    }


def _period_bars(bars, keyfn, now_key):
    """Group daily bars by keyfn; return (H, L, C, label) of the last COMPLETED group (not the current one)."""
    groups = {}
    for b in bars:
        k = keyfn(dt.datetime.fromtimestamp(b[0], IST).date())
        g = groups.setdefault(k, [b[2], b[3], b[4]])
        g[0], g[1], g[2] = max(g[0], b[2]), min(g[1], b[3]), b[4]
    done = [k for k in sorted(groups) if k != now_key]
    if not done:
        return None
    k = done[-1]
    return (*groups[k], k)


def support_resistance(h, l, c, price, look=250, w=5, tol=0.015):
    """Swing highs/lows (a bar higher/lower than the w bars on each side) over the last `look` bars, merged when
    within 1.5% of each other; nearest three below the price are support, nearest three above are resistance."""
    n = len(c)
    s0 = max(w, n - look)
    lv = []
    for i in range(s0, n - w):
        if h[i] == max(h[i - w:i + w + 1]):
            lv.append(h[i])
        if l[i] == min(l[i - w:i + w + 1]):
            lv.append(l[i])
    lv.sort()
    merged = []
    for v in lv:
        if merged and abs(v / merged[-1][0] - 1) < tol:
            merged[-1][1].append(v)
            merged[-1][0] = sum(merged[-1][1]) / len(merged[-1][1])
        else:
            merged.append([v, [v]])
    levels = [(m[0], len(m[1])) for m in merged]
    sup = sorted([x for x in levels if x[0] < price * (1 - 0.002)], key=lambda x: -x[0])[:3]
    res = sorted([x for x in levels if x[0] > price * (1 + 0.002)], key=lambda x: x[0])[:3]
    return [{"price": round(v, 2), "touches": t} for v, t in sup], [{"price": round(v, 2), "touches": t} for v, t in res]


def technicals(bars, now=None):
    """bars: [[t, o, h, l, c, v], ...] daily, oldest first (Angel One candles)."""
    if not bars or len(bars) < 30:
        return None
    now = now or time.time()
    t = np.array([b[0] for b in bars], float)
    h, l, c, v = (np.array([b[i] for b in bars], float) for i in (2, 3, 4, 5))
    price = float(c[-1])
    out = {"price": price, "bar_date": dt.datetime.fromtimestamp(t[-1], IST).date().isoformat(), "bars": len(bars)}
    emas = {}
    for n in (20, 50, 200):
        e = ta.ema(c, n)
        emas[n] = None if np.isnan(e[-1]) else round(float(e[-1]), 2)
    out["ema"] = emas
    above = [n for n in (20, 50, 200) if emas[n] is not None and price > emas[n]]
    known = [n for n in (20, 50, 200) if emas[n] is not None]
    out["above"] = above
    if len(known) == 3:
        if len(above) == 3:
            out["trend"] = "Uptrend: price is above its 20, 50 and 200-day averages."
        elif not above:
            out["trend"] = "Downtrend: price is below its 20, 50 and 200-day averages."
        elif 200 in above:
            out["trend"] = "Long-term uptrend, short-term weak: above the 200-day average but below " + " and ".join(f"{n}-day" for n in known if n not in above) + "."
        else:
            out["trend"] = "Long-term downtrend: below the 200-day average, though above the " + " and ".join(f"{n}-day" for n in above) + "."
    else:
        out["trend"] = "Not enough history for all three averages."
    r = ta.rsi(c, 14)
    out["rsi"] = None if np.isnan(r[-1]) else round(float(r[-1]), 1)
    rs = out["rsi"]
    out["rsi_text"] = (None if rs is None else "Overbought: the price has run up fast" if rs >= 70 else
                       "Positive momentum" if rs >= 50 else "Weak momentum" if rs > 30 else "Oversold: the price has fallen fast")
    m, s, hist = ta.macd(c)
    if not np.isnan(s[-1]):
        out["macd"] = {"macd": round(float(m[-1]), 2), "signal": round(float(s[-1]), 2), "hist": round(float(hist[-1]), 2)}
        rising = len(hist) > 1 and not np.isnan(hist[-2]) and hist[-1] > hist[-2]
        out["macd_text"] = ("MACD is above its signal line: momentum is up" if hist[-1] > 0 else "MACD is below its signal line: momentum is down") + \
                           (", and improving." if rising else ", and fading.")
    else:
        out["macd"], out["macd_text"] = None, None
    yr = c[-252:]
    hi52, lo52 = float(h[-252:].max()), float(l[-252:].min())
    out["high52"], out["low52"] = round(hi52, 2), round(lo52, 2)
    out["pos52"] = round((price - lo52) / (hi52 - lo52) * 100, 1) if hi52 > lo52 else None
    out["from_high"] = round((price / hi52 - 1) * 100, 1)
    cut = t[-1] - 365 * 86400
    idx = int(np.searchsorted(t, cut))
    out["ret_1y"] = round((price / c[idx] - 1) * 100, 1) if idx < len(c) - 1 and t[0] <= cut + 7 * 86400 else None
    a = ta.atr(h, l, c, 14)
    out["atr"] = None if np.isnan(a[-1]) else round(float(a[-1]), 2)
    out["atr_pct"] = None if out["atr"] is None else round(out["atr"] / price * 100, 2)
    if len(v) >= 50 and v[-50:].mean() > 0:
        ratio = float(v[-20:].mean() / v[-50:].mean())
        out["vol_ratio"] = round(ratio, 2)
        out["vol_text"] = ("Volume is rising: the last 20 days traded more than the 50-day average." if ratio > 1.2 else
                           "Volume is falling: the last 20 days traded less than the 50-day average." if ratio < 0.8 else
                           "Volume is steady.")
    else:
        out["vol_ratio"], out["vol_text"] = None, None
    out["support"], out["resistance"] = support_resistance(h, l, c, price)
    # pivots for the next session / week / month, from the last COMPLETED day / week / month
    today = dt.datetime.fromtimestamp(now, IST)
    last_day = dt.datetime.fromtimestamp(t[-1], IST).date()
    session_open = last_day == today.date() and (today.hour, today.minute) < (15, 30)
    di = -2 if session_open and len(bars) > 1 else -1
    piv = {"daily": {"from": dt.datetime.fromtimestamp(t[di], IST).date().isoformat(), **pivots(h[di], l[di], c[di])}}
    wk = _period_bars(bars, lambda d: d.isocalendar()[:2], today.date().isocalendar()[:2])
    if wk:
        piv["weekly"] = {"from": "week %d of %d" % (wk[3][1], wk[3][0]), **pivots(*wk[:3])}
    mo = _period_bars(bars, lambda d: (d.year, d.month), (today.year, today.month))
    if mo:
        piv["monthly"] = {"from": dt.date(mo[3][0], mo[3][1], 1).strftime("%b %Y"), **pivots(*mo[:3])}
    for p in piv.values():
        for k, lv in p.items():
            if isinstance(lv, dict):
                p[k] = {kk: round(float(vv), 2) for kk, vv in lv.items()}
    out["pivots"] = piv
    return out


# ============================================================== fair value
def own_pe_history(eps_annual, monthly, current_pe, price):
    """PE at each financial-year end (March close / that year's diluted EPS). Used only when the latest one agrees with
    NSE's current PE within 2x (guards against unadjusted splits / bonuses in either series)."""
    by_month = {(d.year, d.month): cl for d, cl in monthly}
    pes = []
    for d, e in eps_annual:
        dd = dt.date.fromisoformat(d[:10])
        cl = by_month.get((dd.year, dd.month))
        if cl and e and e > 0:
            pes.append((d, cl / e))
    if len(pes) < 3 or not current_pe or current_pe <= 0:
        return None, pes
    latest_eps = eps_annual[-1][1]
    if not latest_eps or latest_eps <= 0:
        return None, pes
    chk = price / latest_eps
    if not (0.5 <= chk / current_pe <= 2):
        return None, pes
    return statistics.median(p for _, p in pes[-5:]), pes


def fair_value(price, fm, ym, own_median):
    methods = []
    eps = fm.get("eps_ttm")
    if eps and eps > 0 and fm.get("sector_pe") and fm["sector_pe"] > 0:
        methods.append({"name": "Earnings per share × sector PE", "value": round(eps * fm["sector_pe"], 2),
                        "note": f"₹{eps:.2f} × {fm['sector_pe']:.1f} (NSE sector PE)"})
    if eps and eps > 0 and own_median:
        methods.append({"name": "Earnings per share × its own median PE", "value": round(eps * own_median, 2),
                        "note": f"₹{eps:.2f} × {own_median:.1f} (median of its financial-year-end PEs)"})
    n = (ym or {}).get("numberOfAnalystOpinions")
    if (ym or {}).get("targetMeanPrice") and n and n >= 3:
        methods.append({"name": f"Analyst consensus target ({int(n)} analysts)", "value": round(ym["targetMeanPrice"], 2),
                        "note": f"range ₹{ym.get('targetLowPrice') or 0:,.0f} to ₹{ym.get('targetHighPrice') or 0:,.0f}"})
    if not methods:
        return None
    vals = sorted(m["value"] for m in methods)
    lo, hi = vals[0], vals[-1]
    if len(vals) == 1:
        lo, hi = vals[0] * 0.9, vals[0] * 1.1
    mid = statistics.median(vals)
    return {"low": round(lo, 2), "high": round(hi, 2), "mid": round(mid, 2), "methods": methods,
            "upside": round((mid / price - 1) * 100, 1) if price else None}


# ============================================================== scorecard
WEIGHTS = {"quality": 15, "growth": 15, "profitability": 15, "strength": 15, "valuation": 15, "momentum": 15, "ownership": 10}
LABELS = {"quality": "Business quality", "growth": "Growth", "profitability": "Profitability", "strength": "Financial strength",
          "valuation": "Valuation", "momentum": "Momentum (price trend)", "ownership": "Ownership"}
GROWTH_STEPS = [(20, 35), (12, 28), (8, 20), (4, 12), (0, 5)]
QTR_STEPS = [(15, 15), (5, 10), (0, 5)]
ROE_STEPS = [(20, 35), (15, 28), (10, 18), (5, 8)]


def _sub(parts):
    """parts: [(points or None, max)]. Score = earned / max of the parts we have data for x 100.
    Fewer than half the points available -> None (not enough data)."""
    total = sum(mx for _, mx in parts)
    have = [(p, mx) for p, mx in parts if p is not None]
    got_max = sum(mx for _, mx in have)
    if not total or got_max < total / 2:
        return None
    return round(sum(p for p, _ in have) / got_max * 100)


def scorecard(fm, tech, own, fair, price):
    fin = fm["kind"] in ("bank", "lender", "insurer")
    subs = {}
    # Business quality
    if fin:
        py = fm.get("profitable_years")
        parts = [(band(fm.get("roe_avg3"), [(18, 40), (14, 30), (10, 20), (6, 10)]), 40),
                 (band(fm.get("roa"), [(1.8, 30), (1.2, 22), (0.8, 12), (0.01, 5)]), 30),
                 (None if not py and not fm.get("profit_years_n") else round(30 * py / fm["profit_years_n"]), 30)]
        why = f"Return on equity (3-yr avg) {fmt_pct(fm.get('roe_avg3'))}, return on assets {fmt_pct(fm.get('roa'), 2)}, profitable in {py if py is not None else '—'} of the last {fm.get('profit_years_n') or '—'} years"
    else:
        fy, fyn = fm.get("fcf_positive_years"), fm.get("fcf_years")
        parts = [(band(fm.get("roe_avg3"), [(20, 40), (15, 30), (10, 20), (5, 10)]), 40),
                 (band(fm.get("op_margin"), [(20, 30), (12, 22), (6, 12), (0.01, 5)]), 30),
                 (None if not fyn else round(30 * fy / fyn), 30)]
        why = f"Return on equity (3-yr avg) {fmt_pct(fm.get('roe_avg3'))}, operating margin {fmt_pct(fm.get('op_margin'))}, free cash flow positive in {fy if fy is not None else '—'} of {fyn or '—'} years"
    subs["quality"] = (_sub(parts), why)
    # Growth
    parts = [(band(fm.get("rev_cagr3"), GROWTH_STEPS), 35), (band(fm.get("profit_cagr3"), GROWTH_STEPS), 35),
             (band(fm.get("rev_growth_q"), QTR_STEPS), 15), (band(fm.get("profit_growth_q"), QTR_STEPS), 15)]
    subs["growth"] = (_sub(parts), f"{'Income' if fin else 'Revenue'} grew {fmt_pct(fm.get('rev_cagr3'))} a year and profit {fmt_pct(fm.get('profit_cagr3'))} a year over 3 years; latest quarter vs a year ago: {fmt_pct(fm.get('rev_growth_q'), sign=True)} / {fmt_pct(fm.get('profit_growth_q'), sign=True)}")
    # Profitability
    nm_steps = [(25, 35), (15, 28), (10, 20), (5, 12), (0.01, 5)] if fin else [(20, 35), (12, 28), (8, 20), (4, 12), (0.01, 5)]
    if fin:
        parts = [(band(fm.get("net_margin"), nm_steps), 35), (band(fm.get("roe"), ROE_STEPS), 35),
                 (band(fm.get("roa"), [(1.8, 30), (1.2, 22), (0.8, 12), (0.01, 5)]), 30)]
        why = f"Net margin {fmt_pct(fm.get('net_margin'))}, return on equity {fmt_pct(fm.get('roe'))}, return on assets {fmt_pct(fm.get('roa'), 2)}"
    else:
        parts = [(band(fm.get("net_margin"), nm_steps), 35), (band(fm.get("roe"), ROE_STEPS), 35),
                 (band(fm.get("roce"), [(20, 30), (15, 22), (10, 14), (5, 6)]), 30)]
        why = f"Net margin {fmt_pct(fm.get('net_margin'))}, return on equity {fmt_pct(fm.get('roe'))}, return on capital employed {fmt_pct(fm.get('roce'))}"
    subs["profitability"] = (_sub(parts), why)
    # Financial strength
    if fin:
        lq = fm.get("loss_quarters")
        parts = [(band(fm.get("roa"), [(1.5, 40), (1.0, 30), (0.6, 18), (0.01, 6)]), 40),
                 (band(fm.get("book_cagr3"), [(15, 30), (10, 22), (5, 12), (0, 4)]), 30),
                 (None if lq is None else (30 if lq == 0 else 10 if lq == 1 else 0), 30)]
        why = f"Lender: debt is its raw material, so debt ratios are skipped. Return on assets {fmt_pct(fm.get('roa'), 2)}, book value growth {fmt_pct(fm.get('book_cagr3'))} a year, loss-making quarters in the last 5: {lq if lq is not None else '—'}. Bad loans and capital adequacy are not in these free sources"
    else:
        parts = [(band_low(fm.get("de"), [(0.1, 40), (0.5, 30), (1.0, 20), (2.0, 10)]), 40),
                 (band(fm.get("interest_cover"), [(10, 30), (5, 22), (3, 15), (1.5, 7)]) if fm.get("de") is None or fm["de"] > 0.05 else 30, 30),
                 (band(fm.get("current_ratio"), [(1.5, 30), (1.2, 22), (1.0, 12)]), 30)]
        why = f"Debt to equity {fmt_x(fm.get('de'), 2)}, profit covers interest {fmt_x(fm.get('interest_cover'))} times, current ratio {fmt_x(fm.get('current_ratio'), 2)}"
    subs["strength"] = (_sub(parts), why)
    # Valuation
    pe, spe = fm.get("pe"), fm.get("sector_pe")
    rel = pe / spe if pe and spe and pe > 0 and spe > 0 else None
    peg = pe / fm["profit_cagr3"] if pe and pe > 0 and fm.get("profit_cagr3") and fm["profit_cagr3"] > 0 else None
    upside = fair.get("upside") if fair else None
    rel_pts = 0 if pe is not None and pe <= 0 else band_low(rel, [(0.7, 40), (0.9, 32), (1.1, 24), (1.4, 12), (1e9, 4)])
    if fin:
        p2 = (band_low(fm.get("pb"), [(1, 30), (2, 22), (3, 14), (5, 6)]), 30)
        mid_txt = f"price to book {fmt_x(fm.get('pb'), 2)}"
    else:
        p2 = (band_low(peg, [(1, 30), (1.5, 22), (2, 14), (3, 6)]) if peg is not None else (0 if fm.get("profit_cagr3") is not None and fm["profit_cagr3"] <= 0 and pe else None), 30)
        mid_txt = f"PE ÷ profit growth (PEG) {fmt_x(peg, 2)}"
    parts = [(rel_pts, 40), p2, (band(upside, [(20, 30), (10, 22), (0, 12)]), 30)]
    subs["valuation"] = (_sub(parts), f"PE {fmt_x(pe)} vs sector PE {fmt_x(spe)}, {mid_txt}, fair-value mid {fmt_pct(upside, sign=True)} from the price")
    # Momentum
    if tech:
        e, rsi = tech["ema"], tech.get("rsi")
        rsi_pts = None if rsi is None else (20 if 50 <= rsi <= 70 else 10 if 40 <= rsi < 50 or 70 < rsi <= 80 else 0)
        parts = [(None if e[20] is None else 15 * (price > e[20]), 15), (None if e[50] is None else 15 * (price > e[50]), 15),
                 (None if e[200] is None else 25 * (price > e[200]), 25), (rsi_pts, 20),
                 (band(tech.get("pos52"), [(70, 15), (40, 8)]), 15),
                 (None if not tech.get("macd") else 10 * (tech["macd"]["hist"] > 0), 10)]
        subs["momentum"] = (_sub(parts), f"Above {len(tech['above'])} of 3 moving averages, RSI {fmt_x(rsi)}, {fmt_x(tech.get('pos52'), 0)}% of the way up its 52-week range")
    else:
        subs["momentum"] = (None, "No daily price history available")
    # Ownership
    shp = own.get("shareholding") or []
    prom = shp[-1]["promoter"] if shp else None
    chg = (shp[-1]["promoter"] - shp[-4 if len(shp) >= 4 else 0]["promoter"]) if len(shp) >= 2 and shp[-1]["promoter"] is not None and shp[0]["promoter"] is not None else None
    inst = own.get("institutions")
    if prom is not None and prom == 0:
        p_pts, c_pts = 25, 30          # widely held, no promoter group
        ptxt = "no promoter group (widely held)"
    else:
        p_pts = band(prom, [(50, 35), (35, 28), (25, 18), (0, 8)])
        c_pts = None if chg is None else (30 if chg >= -0.5 else 15 if chg >= -2 else 0)
        ptxt = f"promoters hold {fmt_pct(prom, 2)} ({'change ' + fmt_pct(chg, 2, sign=True) + ' over the last year' if chg is not None else 'trend unknown'})"
    parts = [(p_pts, 35), (c_pts, 30), (band(inst, [(30, 35), (15, 25), (5, 12), (0, 5)]), 35)]
    subs["ownership"] = (_sub(parts), f"{ptxt[0].upper() + ptxt[1:]}, institutions {fmt_pct(inst)}. Pledged shares are not in these free sources")
    rows, tw, acc = [], 0, 0
    for k in WEIGHTS:
        sc, why = subs[k]
        rows.append({"id": k, "label": LABELS[k], "score": sc, "weight": WEIGHTS[k], "reason": why if sc is not None else "Not enough data: " + why})
        if sc is not None:
            tw += WEIGHTS[k]
            acc += sc * WEIGHTS[k]
    overall = round(acc / tw) if tw >= 50 else None
    label = None if overall is None else "Strong" if overall >= 75 else "Good" if overall >= 60 else "Average" if overall >= 45 else "Weak"
    up = fair.get("upside") if fair else None
    if overall is None:
        view = None
    elif up is not None:
        view = "Buy" if overall >= 60 and up >= 10 else "Avoid" if overall < 45 or up <= -20 else "Hold"
    else:
        view = "Buy" if overall >= 70 else "Avoid" if overall < 45 else "Hold"
    return {"overall": overall, "label": label, "view": view, "subs": rows, "weight_used": tw}


# ============================================================== peers
def find_peers(sym, nse, max_peers=6):
    ind, pool = universe.industry_pool(sym)
    if not pool:
        return {"industry": ind, "rows": [], "error": "No same-industry companies found in NSE's index lists"}
    pool = pool[:80]
    try:
        q = fetch_y_quotes([sym + ".NS"] + [p + ".NS" for p in pool])
    except SourceError as e:
        return {"industry": ind, "rows": [], "error": str(e)}
    qs = {r["symbol"][:-3]: r for r in ((q.get("quoteResponse") or {}).get("result") or []) if r.get("symbol", "").endswith(".NS")}
    me = qs.get(sym, {})
    mc0 = me.get("marketCap") or nse.get("mcap")
    cands = [s for s in pool if qs.get(s, {}).get("marketCap")]
    cands.sort(key=lambda s: abs(math.log(qs[s]["marketCap"] / mc0)) if mc0 else -qs[s]["marketCap"])
    cands = cands[:8]
    det = {}

    def one(s):
        try:
            return s, parse_nse_symbol(fetch_nse_symbol(s))
        except Exception:
            return s, None
    with cf.ThreadPoolExecutor(3) as ex:
        for s, d in ex.map(one, cands):
            det[s] = d
    same = lambda s: det.get(s) and nse.get("basic_industry") and det[s].get("basic_industry") == nse.get("basic_industry")
    close = lambda s: det.get(s) and nse.get("industry") and det[s].get("industry") == nse.get("industry")
    ranked = [s for s in cands if same(s)] + [s for s in cands if close(s) and not same(s)] + [s for s in cands if not same(s) and not close(s)]
    rows = []
    for s in ranked[:max_peers]:
        y, n = qs[s], det.get(s) or {}
        key = universe._eq_key(s)
        rows.append({"symbol": s, "name": n.get("name") or y.get("longName") or y.get("shortName") or s, "key": key,
                     "pe": n.get("pe") if n.get("pe") is not None else _r(y.get("trailingPE")),
                     "mcap": n.get("mcap") or y.get("marketCap"), "ret_1y": _r(y.get("fiftyTwoWeekChangePercent")),
                     "price": y.get("regularMarketPrice"), "match": "same business" if same(s) else "same industry" if close(s) else "same sector",
                     "basic_industry": n.get("basic_industry")})
    return {"industry": ind, "rows": rows, "self": {"pe": nse.get("pe"), "mcap": nse.get("mcap"), "ret_1y": _r(me.get("fiftyTwoWeekChangePercent"))},
            "error": None}


# ============================================================== business text
def segments_text(summary):
    if not summary:
        return None
    sents = re.split(r"(?<=[.])\s+(?=[A-Z])", summary)
    hit = [s for s in sents if re.search(r"\bsegments?\b", s, re.I)]
    return " ".join(hit[:2]) or None


def not_do_lines(nse, fm, corp, kind):
    """Only statements a source supports. Each line names where it comes from."""
    out = []
    if kind == "company" and (nse.get("industry") or nse.get("basic_industry")):
        out.append(f"Not a bank or lender: NSE classifies it as {nse.get('basic_industry') or nse.get('industry')}.")
    if kind == "company" and fm.get("debt") == 0:
        out.append("Has no borrowings on its books (total debt ₹0, Yahoo Finance).")
    shp = (corp or {}).get("shareholding") or []
    if shp and shp[-1]["promoter"] == 0:
        out.append("Has no promoter group: all shares are held by the public (NSE shareholding pattern).")
    if corp and corp.get("actions_known") and not corp.get("dividends"):
        acts = corp.get("actions") or []
        oldest = min((_date(a.get("exdate")) for a in acts if _date(a.get("exdate"))), default=None)
        if not acts or (oldest and (dt.date.today() - oldest).days > 730):
            out.append("Has not paid a dividend recently (none in NSE's corporate-actions list).")
    return out


# ============================================================== assemble (pure; tested)
def assemble(ins, raw, now=None):
    """raw: {'nse_symbol','nse_corp','y_summary','y_ts','y_chart','bars','peers'} -> report dict. Missing raw parts -> '—'."""
    now = now or time.time()
    errors = list(raw.get("errors") or [])
    nse = {}
    try:
        nse = parse_nse_symbol(raw.get("nse_symbol")) if raw.get("nse_symbol") else {}
    except SourceError as e:
        errors.append({"source": "NSE quote", "message": str(e)})
    corp = parse_nse_corp(raw["nse_corp"], nse.get("shares")) if raw.get("nse_corp") else None
    ys = None
    try:
        ys = parse_y_summary(raw["y_summary"]) if raw.get("y_summary") else None
    except SourceError as e:
        errors.append({"source": "Yahoo Finance summary", "message": str(e)})
    ts = parse_y_ts(raw.get("y_ts")) if raw.get("y_ts") else {}
    ym = (ys or {}).get("m") or {}
    kind = company_kind(nse, (ys or {}).get("profile"))
    fm = financial_metrics(nse, corp, ys, ts, kind)
    tech = technicals(raw.get("bars") or [], now)
    if tech and nse.get("year_high") and nse.get("year_low") and nse["year_high"] > nse["year_low"]:
        # NSE's official 52-week range is adjusted for splits / bonuses; prefer it over the candle-based one
        if abs(tech["high52"] / nse["year_high"] - 1) > 0.25 or abs(tech["low52"] / nse["year_low"] - 1) > 0.25:
            tech["warning"] = "The daily price history differs from NSE's 52-week range; it may include an unadjusted split or bonus."
        tech["high52"], tech["low52"] = nse["year_high"], nse["year_low"]
        tech["pos52"] = round(min(100, max(0, (tech["price"] - nse["year_low"]) / (nse["year_high"] - nse["year_low"]) * 100)), 1)
        tech["from_high"] = round((tech["price"] / nse["year_high"] - 1) * 100, 1)
        tech["range_source"] = "NSE"
    price = nse.get("price") or (tech or {}).get("price") or ym.get("currentPrice")      # NSE last price first
    own_med, pe_hist = own_pe_history(fm.get("eps_annual") or [], parse_y_chart(raw.get("y_chart")) if raw.get("y_chart") else [],
                                      nse.get("pe"), price) if price else (None, [])
    fair = fair_value(price, fm, ym, own_med) if price else None
    own = {"shareholding": (corp or {}).get("shareholding") or [],
           "institutions": _r(ym["heldPercentInstitutions"] * 100) if ym.get("heldPercentInstitutions") is not None else None,
           "insiders": _r(ym["heldPercentInsiders"] * 100) if ym.get("heldPercentInsiders") is not None else None}
    score = scorecard(fm, tech, own, fair, price)
    score["fair"] = fair
    score["pe_history"] = [{"year": fy_label(d), "pe": round(p, 1)} for d, p in pe_hist]
    score["own_median_pe"] = _r(own_med)
    score["note"] = NOTE
    prof = (ys or {}).get("profile") or {}
    src_nse = "NSE (nseindia.com)"
    src_y = "Yahoo Finance"
    meet = next((m for m in sorted((corp or {}).get("meetings") or [], key=lambda m: m["date"])
                 if m["date"] >= dt.datetime.fromtimestamp(now, IST).date().isoformat()), None)
    business = {
        "sources": [s for s in [src_nse if nse else None, src_y + " company profile" if prof.get("summary") else None] if s],
        "description": prof.get("summary"), "segments": segments_text(prof.get("summary")),
        "classification": {"macro": nse.get("macro"), "sector": nse.get("sector"), "industry": nse.get("industry"),
                           "basic_industry": nse.get("basic_industry")},
        "mcap": nse.get("mcap"), "mcap_text": fmt_cr(nse.get("mcap")), "cap_category": cap_category(nse.get("indices")),
        "listed": nse.get("listed"), "website": prof.get("website"), "employees": prof.get("employees"), "city": prof.get("city"),
        "kind": kind, "not_do": not_do_lines(nse, fm, corp, kind), "ownership": own,
        "next_meeting": meet,
    }
    q = (corp or {}).get("quarters") or []
    rows = []

    def row(k, v, hint=None):
        rows.append({"k": k, "v": v, "hint": hint})
    fin = kind in ("bank", "lender", "insurer")
    row("Revenue (last 12 months)" if not fin else "Total income (last 12 months)", fmt_cr(fm["revenue_ttm"]), "Consolidated, Yahoo Finance")
    row("Profit (last 12 months)", fmt_cr(fm["profit_ttm"]), "Net profit for shareholders")
    row("Net margin", fmt_pct(fm["net_margin"]), "Profit kept from each ₹100 of revenue")
    if not fin:
        row("Operating margin", fmt_pct(fm["op_margin"]), "Profit from the main business before interest and tax")
    rl = "Income" if fin else "Revenue"
    row(f"{rl} growth, latest quarter vs a year ago", fmt_pct(fm["rev_growth_q"], sign=True))
    row("Profit growth, latest quarter vs a year ago", fmt_pct(fm["profit_growth_q"], sign=True))
    row(f"{rl} growth per year ({fm.get('rev_cagr_years') or 3} yrs)", fmt_pct(fm["rev_cagr3"], sign=True))
    row(f"Profit growth per year ({fm.get('rev_cagr_years') or 3} yrs)", fmt_pct(fm["profit_cagr3"], sign=True))
    row("Return on equity (ROE)", fmt_pct(fm["roe"]), "Profit made on shareholders' money")
    if fin:
        row("Return on assets (ROA)", fmt_pct(fm["roa"], 2), "For a lender, above 1% is healthy")
        row("Book value growth per year", fmt_pct(fm["book_cagr3"], sign=True))
    else:
        row("Return on capital employed (ROCE)", fmt_pct(fm["roce"]), "Profit on all money used in the business")
        row("Total debt", fmt_cr(fm["debt"]))
        row("Debt to equity", fmt_x(fm["de"], 2), "Below 0.5 is comfortable")
        row("Cash and investments", fmt_cr(fm["cash"]))
        row("Cash from operations (12 months)", fmt_cr(fm["ocf_ttm"]))
        row("Free cash flow (12 months)", fmt_cr(fm["fcf_ttm"]), "Cash left after spending on the business")
    row("Earnings per share (12 months)", fmt_rs(fm["eps_ttm"]))
    row("Dividend paid, last 12 months", fmt_rs(fm["div_12m"]) + " per share" if fm["div_12m"] else ("None" if fm["div_12m"] == 0 else "—"), "From NSE corporate actions")
    row("Dividend yield", fmt_pct(fm["div_yield"], 2))
    vrows = [{"k": "PE (price ÷ earnings)", "v": fmt_x(fm["pe"]), "hint": "NSE"},
             {"k": f"Sector PE ({nse.get('sector_index') or 'sector'})", "v": fmt_x(fm["sector_pe"]), "hint": "NSE"},
             {"k": "Price to book", "v": fmt_x(fm["pb"], 2), "hint": None},
             {"k": "52-week high", "v": fmt_rs(nse.get("year_high")), "hint": "NSE"},
             {"k": "52-week low", "v": fmt_rs(nse.get("year_low")), "hint": "NSE"}]
    if own_med:
        vrows.insert(2, {"k": "Its own median PE (past years)", "v": fmt_x(own_med), "hint": ", ".join(f"{x['year']} {x['pe']}" for x in score["pe_history"][-5:])})
    summary = []
    if fm["rev_cagr3"] is not None and fm["profit_cagr3"] is not None:
        summary.append(f"Over about {fm.get('rev_cagr_years') or 3} years {'income' if fin else 'revenue'} grew {fm['rev_cagr3']:.1f}% a year and profit {fm['profit_cagr3']:.1f}% a year.")
    if fm["net_margin"] is not None:
        summary.append(f"It keeps about ₹{fm['net_margin']:.0f} as profit from every ₹100 of revenue.")
    if not fin and fm["de"] is not None:
        summary.append("It has very little debt." if fm["de"] < 0.1 else f"Debt is {fm['de']:.2f} times its equity" + (" (comfortable)." if fm["de"] <= 0.5 else " (watch this)." if fm["de"] <= 1.5 else " (high)."))
    if fm["pe"] and fm["sector_pe"]:
        summary.append(f"The share trades at {fm['pe']:.1f} times earnings vs {fm['sector_pe']:.1f} for its sector " +
                       ("(cheaper than the sector)." if fm["pe"] < fm["sector_pe"] * 0.9 else "(dearer than the sector)." if fm["pe"] > fm["sector_pe"] * 1.1 else "(about the same as the sector)."))
    financials = {"sources": [s for s in [src_nse + " results filings" if q else None, src_y + " (consolidated figures)" if ys or ts else None] if s],
                  "summary": summary, "rows": rows, "valuation": vrows, "quarters": q[:8],
                  "quarters_basis": q[0]["basis"] if q else None, "unit_checked": (corp or {}).get("unit_checked"),
                  "annual": [{"year": a["year"], "revenue": fmt_cr(a["revenue"]), "profit": fmt_cr(a["profit"]),
                              "fcf": fmt_cr(a["fcf"]) if not fin else "—"} for a in fm["annual"]],
                  "metrics": {k: v for k, v in fm.items() if k not in ("annual", "eps_annual")}}
    peers = raw.get("peers") or {"rows": [], "error": "not fetched"}
    rep = {"key": ins["key"], "symbol": ins.get("display") or ins.get("symbol"), "name": nse.get("name") or ins.get("name"),
           "price": price, "asof": now, "kind": kind, "business": business, "financials": financials, "score": score,
           "technicals": {"sources": ["Angel One daily candles"] if tech else [], **(tech or {})}, "peers": peers,
           "errors": errors, "note": NOTE, "cache_seconds": TTL}
    return rep


# ============================================================== fetch everything (network)
def collect(ins, prov):
    sym = ins.get("display") or ins["symbol"].replace("-EQ", "")
    ysym = sym + ".NS"
    raw, errors = {}, []
    jobs = {
        "nse_symbol": lambda: fetch_nse_symbol(sym), "nse_corp": lambda: fetch_nse_corp(sym),
        "y_summary": lambda: fetch_y_summary(ysym), "y_ts": lambda: fetch_y_ts(ysym), "y_chart": lambda: fetch_y_chart(ysym),
        "bars": lambda: prov.history(ins["key"], "1D", time.time() - 560 * 86400, None)["bars"] if prov else None,
    }
    names = {"nse_symbol": "NSE quote", "nse_corp": "NSE results & shareholding", "y_summary": "Yahoo Finance summary",
             "y_ts": "Yahoo Finance annual figures", "y_chart": "Yahoo Finance monthly prices", "bars": "Angel One daily candles"}
    with cf.ThreadPoolExecutor(6) as ex:
        futs = {k: ex.submit(f) for k, f in jobs.items()}
        for k, f in futs.items():
            try:
                raw[k] = f.result(timeout=45)
            except Exception as e:
                errors.append({"source": names[k], "message": str(getattr(e, "detail", None) or e)[:200]})
    try:
        nse = parse_nse_symbol(raw["nse_symbol"]) if raw.get("nse_symbol") else {}
    except SourceError:
        nse = {}
    try:
        raw["peers"] = find_peers(sym, nse)
    except Exception as e:
        raw["peers"] = {"rows": [], "error": str(e)[:200]}
    raw["errors"] = errors
    return raw


def report(key, prov):
    ins = I.get(key)
    if not ins:
        raise ValueError("Unknown instrument")
    if ins.get("exch") != "NSE" or ins.get("type") != "EQ":
        raise ValueError("Research reports are for NSE stocks only")
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and time.time() - hit[0] < TTL:
            return {**hit[1], "cached": True}
        lk = _KEY_LOCKS.setdefault(key, threading.Lock())
    with lk:
        hit = _CACHE.get(key)
        if hit and time.time() - hit[0] < TTL:
            return {**hit[1], "cached": True}
        rep = assemble(ins, collect(ins, prov))
        with _LOCK:
            for k in [k for k, v in _CACHE.items() if time.time() - v[0] > TTL]:
                _CACHE.pop(k, None)
            _CACHE[key] = (time.time(), rep)
        return {**rep, "cached": False}

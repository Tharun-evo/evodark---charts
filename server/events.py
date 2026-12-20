"""News and corporate events for one NSE stock, for the chart's event row and the headlines popover.

Sources (free, public, fetched only when a chart opens the symbol; no background timers):
  * NSE corporate announcements  /api/corporate-announcements   -> company filings as news (last 365 days)
  * NSE corporate actions        /api/corporates-corporateActions -> dividend / bonus / split / rights / buyback ex-dates
  * NSE board meetings           /api/corporate-board-meetings  -> results dates (past and announced upcoming)
  * NSE quote API (research.py)                                 -> sector / industry for the "Sector & market" tab
  * Yahoo Finance search news for SYMBOL.NS (thin coverage for Indian stocks)
  * Google News RSS, India edition                              -> stock headlines and sector / macro headlines

The NSE and Yahoo clients are the ones in research.py (shared cookies, rate limiting). Nothing is invented:
every item carries its source and link, and a failed source is listed in "errors". Sentiment / "what this can
mean" lines come from news_impact.py (keyword rules, no AI).
Caches: stock news 5 min, sector news 5 min (per sector), events and sector lookup 6 h.
"""
import concurrent.futures as cf
import datetime as dt
import email.utils
import html
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from . import news_impact as NI
from . import research as R
from .providers.angel import instruments as I

IST = R.IST
NEWS_TTL, EVENTS_TTL = 300, 6 * 3600
ANN_DAYS = 365
MAX_NEWS, MAX_SECTOR = 150, 40
_CACHE, _LOCK, _KEY_LOCKS = {}, threading.Lock(), {}
NSE_ACTIONS_URL = "https://www.nseindia.com/companies-listing/corporate-filings-actions"
NSE_BM_URL = "https://www.nseindia.com/companies-listing/corporate-filings-board-meetings"

# Filings that are routine paperwork, not news (same spirit as the nse-news skill's ignore list).
FILING_IGNORE = re.compile(
    r"newspaper publication|newspaper advertisement|compliance certificate|reg(ulation)?\.? ?74|trading window|"
    r"certificate under|secretarial (compliance|audit)|loss of share certificate|duplicate share|"
    r"statement of investor complaints|reconciliation of share capital|schedule of analyst|"
    r"trading plan under pit|change in (registered )?office address|\besop|\besos|\besps|"
    r"no unpublished price sensitive information|copy of newspaper|spurt in volume", re.I)


# ============================================================== time helpers
def _ist_ts(s, fmts=("%d-%b-%Y %H:%M:%S", "%d-%b-%Y %H:%M", "%d-%b-%Y", "%Y-%m-%d %H:%M:%S")):
    s = (s or "").strip()
    for f in fmts:
        try:
            return int(dt.datetime.strptime(s, f).replace(tzinfo=IST).timestamp())
        except ValueError:
            pass
    return None


def _day_ts(s):
    """Ex-date / meeting date -> 09:15 IST of that day (the session open), so it lands on that day's first bar."""
    t = _ist_ts(s, ("%d-%b-%Y", "%d %b %Y", "%Y-%m-%d"))
    return t + (9 * 3600 + 15 * 60) if t is not None else None


def _rfc822(s):
    try:
        return int(email.utils.parsedate_to_datetime(s).timestamp())
    except Exception:
        return None


def _today_start(now):
    d = dt.datetime.fromtimestamp(now, IST).date()
    return int(dt.datetime(d.year, d.month, d.day, tzinfo=IST).timestamp())


# ============================================================== parsers (pure; tested with recorded fixtures)
def _clean(s):
    return re.sub(r"\s+", " ", html.unescape(s or "")).strip()


def parse_announcements(doc, since=None):
    """NSE corporate announcements -> news items (routine paperwork dropped)."""
    out = []
    for a in doc if isinstance(doc, list) else []:
        t = _ist_ts(a.get("an_dt") or a.get("sort_date"))
        if t is None or (since and t < since):
            continue
        desc, body = _clean(a.get("desc")), _clean(a.get("attchmntText"))
        if FILING_IGNORE.search(desc) or FILING_IGNORE.search(body):
            continue
        body = re.sub(r"^.{0,80}?has informed the Exchange (about|regarding|that)\s*", "", body, flags=re.I)
        title = desc if not body or body.lower().rstrip(".") == desc.lower() else f"{desc}: {body}"
        if len(title) > 220:
            title = title[:217].rsplit(" ", 1)[0] + "…"
        out.append({"t": t, "title": title, "source": "NSE filing", "url": a.get("attchmntFile") or None, "kind": "filing"})
    return out


ACTION_KINDS = [
    ("bonus", r"\bbonus"), ("split", r"split|sub-?division"), ("rights", r"\brights"), ("buyback", r"buy ?-?back"),
    ("demerger", r"demerger|scheme of arrangement"), ("dividend", r"dividend"), ("agm", r"annual general meeting|\bagm\b"),
]
KIND_TITLE = {"bonus": "Bonus issue", "split": "Stock split", "rights": "Rights issue", "buyback": "Buyback", "demerger": "Demerger",
              "dividend": "Dividend", "agm": "Annual general meeting", "earnings": "Results", "board": "Board meeting", "action": "Corporate action"}


def action_kind(subject):
    s = subject or ""
    for k, rx in ACTION_KINDS:
        if re.search(rx, s, re.I):
            return k
    return "action"


def parse_actions(doc, sym, now):
    """NSE corporate actions -> events at the ex-date. 'Annual General Meeting/Dividend' gives a dividend event."""
    out, seen = [], set()
    for a in doc if isinstance(doc, list) else []:
        subj = _clean(a.get("subject"))
        t = _day_ts(a.get("exDate"))
        if not subj or t is None:
            continue
        kind = action_kind(subj)
        if (kind, t) in seen:
            continue
        seen.add((kind, t))
        rec = (a.get("recDate") or "").strip()
        detail = f"{subj.rstrip('. ')}. Ex-date {a.get('exDate')}" + (f", record date {rec}" if rec and rec != "-" else "") + "."
        out.append({"t": t, "kind": kind, "title": KIND_TITLE[kind], "detail": detail, "url": f"{NSE_ACTIONS_URL}?symbol={urllib.parse.quote(sym)}",
                    "upcoming": t >= _today_start(now), "source": "NSE corporate actions"})
    return out


RESULTS_RX = re.compile(r"financial results?|quarterly results|\bresults\b", re.I)


def parse_board_meetings(doc, sym, now):
    """NSE board meetings -> one event per meeting date: 'earnings' when results are on the agenda, else 'board'."""
    by_day = {}
    for b in doc if isinstance(doc, list) else []:
        t = _day_ts(b.get("bm_date"))
        if t is None:
            continue
        text = _clean(f"{b.get('bm_purpose', '')} {b.get('bm_desc', '')}")
        cur = by_day.setdefault(t, {"texts": [], "url": None})
        cur["texts"].append(text)
        cur["url"] = cur["url"] or b.get("ixbrl") or b.get("attachment")
    out = []
    for t, v in sorted(by_day.items()):
        allt = " ".join(v["texts"])
        kind = "earnings" if RESULTS_RX.search(allt) else ("agm" if re.search(r"annual general meeting", allt, re.I) else "board")
        desc = max(v["texts"], key=len)
        desc = re.sub(r"^.{0,80}?has informed the Exchange about ", "", desc, flags=re.I)
        if len(desc) > 260:
            desc = desc[:257].rsplit(" ", 1)[0] + "…"
        title = {"earnings": "Results (board meeting)", "agm": "Annual general meeting", "board": "Board meeting"}[kind]
        out.append({"t": t, "kind": kind, "title": title, "detail": desc, "url": v["url"] or f"{NSE_BM_URL}?symbol={urllib.parse.quote(sym)}",
                    "upcoming": t >= _today_start(now), "source": "NSE board meetings"})
    return out


def parse_yahoo_news(doc, sym):
    """Yahoo search news; keep only items Yahoo links to this stock (SYMBOL.NS / SYMBOL.BO)."""
    want = {sym + ".NS", sym + ".BO"}
    out = []
    for n in (doc or {}).get("news") or []:
        if not want & set(n.get("relatedTickers") or []):
            continue
        t, title = n.get("providerPublishTime"), _clean(n.get("title"))
        if not t or not title:
            continue
        out.append({"t": int(t), "title": title, "source": n.get("publisher") or "Yahoo Finance", "url": n.get("link"), "kind": "news"})
    return out


JUNK_TITLE = re.compile(r"^news by .{1,40} on tradingview|^[a-z]+:[0-9a-f]+:\d+$", re.I)


def parse_google_rss(text):
    """Google News RSS -> [{t, title, source, url}]; the ' - Publisher' suffix is moved into source."""
    out = []
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return out
    for it in root.iter("item"):
        title = _clean(it.findtext("title"))
        src_el = it.find("source")
        src = _clean(src_el.text if src_el is not None else "") or "Google News"
        if src and title.endswith(" - " + src):
            title = title[: -len(src) - 3].strip()
        t = _rfc822(it.findtext("pubDate") or "")
        if not title or t is None or JUNK_TITLE.search(title):
            continue
        out.append({"t": t, "title": title, "source": src, "url": (it.findtext("link") or "").strip() or None, "kind": "news"})
    return out


def short_name(company):
    s = re.sub(r"\b(limited|ltd\.?|the)\b", "", company or "", flags=re.I)
    return re.sub(r"\s+", " ", s).strip(" .,&")


def relevant(title, sym, name):
    """Keep a Google headline only if it names the stock (symbol as a word, the short name, or its first word + stem)."""
    low = title.lower()
    if re.search(r"(?<![a-z0-9])" + re.escape(sym.lower()) + r"(?![a-z0-9])", low):
        return True
    if not name:
        return False
    nl = name.lower()
    if nl in low:
        return True
    w = nl.split()
    if len(w) >= 2 and len(w[0]) >= 3:
        return (w[0] + " " + w[1][:4]) in low
    return len(w) == 1 and len(w[0]) >= 4 and re.search(r"\b" + re.escape(w[0]) + r"\b", low) is not None


def dedupe(items):
    seen, out = set(), []
    for x in sorted(items, key=lambda x: -x["t"]):
        k = re.sub(r"[^a-z0-9]+", "", x["title"].lower())[:90]
        if k in seen:
            continue
        seen.add(k)
        out.append(x)
    return out


# ============================================================== network
def _google(query):
    url = "https://news.google.com/rss/search?" + urllib.parse.urlencode({"q": query, "hl": "en-IN", "gl": "IN", "ceid": "IN:en"})
    req = urllib.request.Request(url, headers={"User-Agent": R.BROWSER_UA, "Accept": "application/rss+xml, application/xml"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return parse_google_rss(R._read(r))
    except urllib.error.HTTPError as e:
        raise R.SourceError(f"Google News answered HTTP {e.code}")
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise R.SourceError(f"Google News unreachable ({getattr(e, 'reason', e)})")


def _nse_dates(days):
    now = dt.datetime.now(IST)
    return (now - dt.timedelta(days=days)).strftime("%d-%m-%Y"), now.strftime("%d-%m-%Y")


def fetch_announcements(sym):
    a, b = _nse_dates(ANN_DAYS)
    return R.NSE.json(f"/api/corporate-announcements?index=equities&symbol={urllib.parse.quote(sym)}&from_date={a}&to_date={b}")


def fetch_actions(sym):
    return R.NSE.json(f"/api/corporates-corporateActions?index=equities&symbol={urllib.parse.quote(sym)}")


def fetch_board_meetings(sym):
    return R.NSE.json(f"/api/corporate-board-meetings?index=equities&symbol={urllib.parse.quote(sym)}")


def fetch_yahoo(sym):
    return R.YAHOO.get(f"/v1/finance/search?q={urllib.parse.quote(sym + '.NS')}&quotesCount=0&newsCount=20&enableFuzzyQuery=false", crumb=False)


def _cached(key, ttl, fn):
    """Per-key cache; concurrent callers for the same key wait for one fetch."""
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
        lk = _KEY_LOCKS.setdefault(key, threading.Lock())
    with lk:
        with _LOCK:
            hit = _CACHE.get(key)
            if hit and time.time() - hit[0] < ttl:
                return hit[1]
        val = fn()
        with _LOCK:
            for k in [k for k, v in _CACHE.items() if time.time() - v[0] > EVENTS_TTL]:
                _CACHE.pop(k, None)
            _CACHE[key] = (time.time(), val)
        return val


def _run(jobs, names):
    raw, errors = {}, []
    with cf.ThreadPoolExecutor(len(jobs) or 1) as ex:
        futs = {k: ex.submit(f) for k, f in jobs.items()}
        for k, f in futs.items():
            try:
                raw[k] = f.result(timeout=40)
            except Exception as e:
                errors.append({"source": names.get(k, k), "message": str(e)[:200]})
    return raw, errors


def _profile(sym):
    """Company name + NSE sector fields (cached 6 h with events)."""
    def load():
        try:
            n = R.parse_nse_symbol(R.fetch_nse_symbol(sym))
            return {"name": n.get("name"), **{k: n.get(k) for k in ("macro", "sector", "industry", "basic_industry")}}
        except Exception as e:
            return {"error": str(e)[:200]}
    return _cached(("profile", sym), EVENTS_TTL, load)


def stock_events(sym, now=None):
    def load():
        n = now or time.time()
        raw, errors = _run({"ca": lambda: fetch_actions(sym), "bm": lambda: fetch_board_meetings(sym)},
                           {"ca": "NSE corporate actions", "bm": "NSE board meetings"})
        ev = parse_actions(raw.get("ca"), sym, n) + parse_board_meetings(raw.get("bm"), sym, n)
        return {"events": sorted(ev, key=lambda e: e["t"]), "errors": errors}
    return _cached(("events", sym), EVENTS_TTL, load)


def stock_news(sym, name, now=None):
    def load():
        q = f'"{name}"' if name else sym
        if name and sym.lower() not in name.lower():
            q = f'("{name}" OR {sym})'
        raw, errors = _run({"ann": lambda: fetch_announcements(sym), "y": lambda: fetch_yahoo(sym),
                            "g": lambda: _google(f"{q} share OR stock when:30d")},
                           {"ann": "NSE corporate announcements", "y": "Yahoo Finance news", "g": "Google News"})
        items = parse_announcements(raw.get("ann"), since=(now or time.time()) - ANN_DAYS * 86400)
        items += parse_yahoo_news(raw.get("y"), sym)
        items += [x for x in raw.get("g") or [] if relevant(x["title"], sym, name)]
        items = [NI.annotate(x) for x in dedupe(items)[:MAX_NEWS]]
        return {"news": items, "errors": errors}
    return _cached(("news", sym), NEWS_TTL, load)


def sector_news(sector, sym):
    def load():
        jobs = {f"q{i}": (lambda q=q: _google(q + " when:7d")) for i, q in enumerate(sector["queries"] + ["RBI FII Nifty market"])}
        raw, errors = _run(jobs, {k: "Google News (sector)" for k in jobs})
        items = dedupe([x for v in raw.values() for x in v])[:MAX_SECTOR]
        return {"items": items, "errors": errors[:1]}
    got = _cached(("sector", sector["id"]), NEWS_TTL, load)
    items = []
    for x in got["items"]:
        y = dict(x)
        y["tag"] = NI.tag(y["title"])
        y["sentiment"], y["effect"] = NI.sector_effect(y["title"], sector, sym)
        items.append(y)
    return {"items": items, "errors": got["errors"]}


EMPTY_NOTE = "News and corporate events are available for NSE stocks."


def build(key, now=None):
    try:
        ins = I.get(key)
    except Exception:
        ins = None
    base = {"news": [], "events": [], "sector": None, "errors": [], "note": NI.DISCLAIMER, "sources": []}
    if not ins or ins.get("exch") != "NSE" or ins.get("type") != "EQ":
        return {**base, "unsupported": EMPTY_NOTE}
    sym = (ins.get("display") or ins["symbol"]).replace("-EQ", "")
    prof = _profile(sym)
    name = short_name(prof.get("name") or ins.get("name") or "")
    with cf.ThreadPoolExecutor(3) as ex:
        fn = ex.submit(stock_news, sym, name, now)
        fe = ex.submit(stock_events, sym, now)
        sector = NI.sector_for(prof) if not prof.get("error") else NI.GENERAL
        fs = ex.submit(sector_news, sector, sym)
        news, events, sec = fn.result(), fe.result(), fs.result()
    errors = news["errors"] + events["errors"] + sec["errors"] + ([{"source": "NSE quote (sector)", "message": prof["error"]}] if prof.get("error") else [])
    return {**base, "symbol": sym, "name": name, "news": news["news"], "events": events["events"],
            "sector": {"id": sector["id"], "label": sector["label"], "industry": prof.get("basic_industry") or prof.get("industry"), "items": sec["items"]},
            "errors": errors,
            "sources": ["NSE corporate announcements, actions and board meetings (nseindia.com)", "Yahoo Finance news", "Google News (India edition)"],
            "cache": {"news": NEWS_TTL, "events": EVENTS_TTL}}

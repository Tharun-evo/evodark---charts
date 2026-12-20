"""Angel One instrument master (scrip master JSON). Downloaded at most once per trading day into data/, expired
derivatives dropped on load, tokens never assumed permanent (the key embeds the token of today's master).

Field units (checked against the file): strike is in paise x? -> strike/100 gives rupees; tick_size in paise."""
import datetime as dt
import json
import re
import threading
import time
import urllib.request

from ... import config

SCRIP_URL = "https://margincalculator.angelone.in/OpenAPI_File/files/OpenAPIScripMaster.json"
FILE = config.DATA / "scrip_master.json"
MAX_AGE = 18 * 3600
SEGMENTS = {"NSE", "BSE", "NFO", "BFO", "MCX", "CDS"}
WS_EXCH = {"NSE": 1, "NFO": 2, "BSE": 3, "BFO": 4, "MCX": 5, "CDS": 13}
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
MONTHS = {m: i for i, m in enumerate(["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], 1)}

_lock = threading.Lock()
STATE = {"loaded": 0, "count": 0, "file_time": None, "error": None, "source": None}
BY_KEY = {}
LIST = []

POPULAR = ["NSE:99926000", "NSE:99926009", "NSE:99926037", "NSE:99926074", "BSE:99919000", "NSE:99926017",
           "NSE:2885", "NSE:1333", "NSE:11536", "NSE:1594", "NSE:4963", "NSE:3045", "NSE:1660", "NSE:10999"]


def _expiry(s):
    if not s:
        return None
    m = re.match(r"(\d{2})([A-Z]{3})(\d{4})", s)
    if not m:
        return None
    try:
        return dt.date(int(m.group(3)), MONTHS[m.group(2)], int(m.group(1))).isoformat()
    except (KeyError, ValueError):
        return None


def _type(x):
    it = x.get("instrumenttype") or ""
    ex = x["exch_seg"]
    if it == "AMXIDX":
        return "INDEX"
    if it.startswith("OPT"):
        return "OPT"
    if it.startswith("FUT"):
        return "FUT"
    if ex in ("NSE", "BSE") and not it:
        sym = x.get("symbol", "")
        if sym.endswith(("-EQ", "-BE", "-BZ", "-SM", "-ST")) or ex == "BSE":
            return "EQ"
        return "OTHER"
    if it == "COMDTY":
        return "SPOT"
    return it or "OTHER"


def download():
    with urllib.request.urlopen(SCRIP_URL, timeout=180) as r:
        raw = r.read()
    if not raw.lstrip().startswith(b"["):
        raise ValueError("scrip master is not a JSON list")
    tmp = FILE.with_suffix(".tmp")
    tmp.write_bytes(raw)
    tmp.replace(FILE)


def load(force=False):
    """Load (downloading when missing or older than MAX_AGE). Returns count."""
    with _lock:
        try:
            if force or not FILE.exists() or time.time() - FILE.stat().st_mtime > MAX_AGE:
                download()
                STATE["source"] = "downloaded"
            else:
                STATE["source"] = "cache"
        except Exception as e:                      # keep yesterday's file rather than nothing
            STATE["error"] = f"download failed: {str(e)[:120]}"
            if not FILE.exists():
                raise
        rows = json.loads(FILE.read_text())
        today = dt.datetime.now(IST).date().isoformat()
        out, by = [], {}
        for x in rows:
            ex = x.get("exch_seg")
            if ex not in SEGMENTS:
                continue
            t = _type(x)
            exp = _expiry(x.get("expiry"))
            if exp and exp < today:
                continue                            # expired contract
            try:
                strike = float(x.get("strike") or 0) / 100.0
                tick = float(x.get("tick_size") or 0) / 100.0
                lot = int(float(x.get("lotsize") or 1))
            except ValueError:
                strike, tick, lot = 0.0, 0.0, 1
            sym = x.get("symbol", "")
            opt = sym[-2:] if t == "OPT" and sym[-2:] in ("CE", "PE") else None
            ins = {"key": f"{ex}:{x['token']}", "exch": ex, "token": x["token"], "symbol": sym,
                   "name": x.get("name", ""), "type": t, "expiry": exp, "strike": strike if strike > 0 else None,
                   "option": opt, "lot": lot, "tick": tick if tick > 0 else 0.05, "itype": x.get("instrumenttype", "")}
            ins["display"] = _display(ins)
            out.append(ins)
            by[ins["key"]] = ins
        LIST[:] = out
        BY_KEY.clear()
        BY_KEY.update(by)
        STATE.update(loaded=time.time(), count=len(out), file_time=FILE.stat().st_mtime, error=STATE.get("error") if STATE.get("source") != "downloaded" else None)
        return len(out)


def _display(i):
    s = i["symbol"]
    if i["type"] == "EQ":
        return s.rsplit("-", 1)[0] if s.endswith(("-EQ", "-BE", "-BZ", "-SM", "-ST")) else s
    if i["type"] == "INDEX":
        return i["name"]
    return s


def ensure():
    if not LIST:
        load()


EXTRA = []   # other instrument sources (public crypto/forex, MT5): objects with get(key) and search(q, exch, itype, limit)


def get(key):
    for x in EXTRA:
        r = x.get(key)
        if r:
            return r
    ensure()
    return BY_KEY.get(key)


_RANK = {"INDEX": 0, "EQ": 1, "FUT": 2, "OPT": 3}
_NAMES = {"t": 0, "names": {}, "rank": {}}


def company_names():
    """Full company names + popularity rank from NSE index lists cached in data/universe (Nifty 50 first)."""
    if time.time() - _NAMES["t"] < 600:
        return _NAMES
    d = config.DATA / "universe"
    names, rank = {}, {}
    for i, fn in enumerate(["NIFTY50", "NIFTYBANK", "NIFTYNEXT50", "NIFTY100", "NIFTY500"]):
        p = d / f"{fn}.json"
        if p.exists():
            for r in json.loads(p.read_text()):
                names.setdefault(r["symbol"], r.get("name") or "")
                rank.setdefault(r["symbol"], i)
    _NAMES.update(t=time.time(), names=names, rank=rank)
    return _NAMES


def search(q, exch=None, itype=None, limit=30, expiry=None, strike=None, option=None):
    extra = []
    if not (expiry or strike or option):
        for x in EXTRA:
            try:
                extra += x.search(q, exch, itype, limit)
            except Exception:
                pass
    if exch and exch not in SEGMENTS or itype in ("CRYPTO", "FOREX", "COMMODITY"):
        return extra[:limit]
    ang = _search_angel(q, exch, itype, limit, expiry, strike, option)
    if not (q or "").strip():
        return ang + extra[:8]
    # interleave: exact symbol matches first from either source
    qq = (q or "").upper().replace("/", "").strip()
    exact = [i for i in extra if i["display"] == qq]
    return (exact + ang + [i for i in extra if i not in exact])[:limit]


def _search_angel(q, exch=None, itype=None, limit=30, expiry=None, strike=None, option=None):
    ensure()
    q = (q or "").strip().upper()
    if not q and not (exch or itype):
        return [BY_KEY[k] for k in POPULAR if k in BY_KEY]
    toks = q.split()
    res = []
    for i in LIST:
        if exch and i["exch"] != exch:
            continue
        if itype and i["type"] != itype:
            continue
        if expiry and i["expiry"] != expiry:
            continue
        if option and i["option"] != option:
            continue
        if strike and (i["strike"] or 0) != float(strike):
            continue
        sym, name, disp = i["symbol"].upper(), i["name"].upper(), i["display"].upper()
        if q == i["token"]:
            score = -10
        elif toks:
            hay = f"{disp} {sym} {name}"
            if not all(t in hay for t in toks):
                continue
            if disp == q or name == q:
                score = 0
            elif disp.startswith(q) or name.startswith(q):
                score = 1 + len(disp) / 100
            else:
                score = 3 + len(disp) / 100
        else:
            score = 5
        score += _RANK.get(i["type"], 4) * 0.5 + (0 if i["exch"] in ("NSE", "NFO") else 0.3)
        pr = company_names()["rank"].get(i["display"] if i["type"] == "EQ" else i["name"])
        if pr is not None:
            score -= 1.2 - pr * 0.15          # well-known index constituents first
        if i["expiry"]:
            score += (dt.date.fromisoformat(i["expiry"]) - dt.date.today()).days / 3650
        res.append((score, i))
    res.sort(key=lambda r: r[0])
    nm = company_names()["names"]
    out = []
    for _, i in res[:limit]:
        full = nm.get(i["display"]) if i["type"] == "EQ" else None
        out.append({**i, "name": full} if full else i)
    return out


def derivatives(name, exch="NFO"):
    """All live futures/options of an underlying name (e.g. NIFTY, RELIANCE)."""
    ensure()
    name = name.upper()
    return [i for i in LIST if i["exch"] == exch and i["name"].upper() == name and i["type"] in ("OPT", "FUT")]


def underlying_spot(name):
    """Cash/index instrument for an F&O underlying name."""
    ensure()
    name = name.upper()
    for i in LIST:
        if i["exch"] == "NSE" and i["type"] == "INDEX" and i["name"].upper() == name:
            return i
    for i in LIST:
        if i["exch"] == "NSE" and i["type"] == "EQ" and i["symbol"].upper() == name + "-EQ":
            return i
    if name == "SENSEX":
        return BY_KEY.get("BSE:99919000")
    return None


def ws_exchange(exch):
    return WS_EXCH.get(exch)

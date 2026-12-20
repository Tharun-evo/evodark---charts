"""Index constituent lists from NSE's public index files (nsearchives / niftyindices CSV), cached daily.
Mapped to Angel One tokens through the instrument master.

Each list is downloaded at most once a day, only when someone opens it (no background timers). If the download
fails the last good copy is used and its date is shown; with no copy at all the caller gets an honest error."""
import csv
import io
import json
import time
import urllib.request

from . import config
from .providers.angel import instruments as I

ARCH = "https://nsearchives.nseindia.com/content/indices/"
NI = "https://www.niftyindices.com/IndexConstituent/"

# (name, label, group, file). Every file name was checked against NSE / NSE Indices on 25 Nov 2026.
CATALOG = [
    ("NIFTY50", "Nifty 50", "Indices", "ind_nifty50list.csv"),
    ("NIFTYNEXT50", "Nifty Next 50", "Indices", "ind_niftynext50list.csv"),
    ("NIFTY100", "Nifty 100", "Indices", "ind_nifty100list.csv"),
    ("NIFTY200", "Nifty 200", "Indices", "ind_nifty200list.csv"),
    ("NIFTY500", "Nifty 500", "Indices", "ind_nifty500list.csv"),
    ("NIFTYBANK", "Bank Nifty", "Indices", "ind_niftybanklist.csv"),
    ("NIFTYMIDCAP50", "Nifty Midcap 50", "Indices", "ind_niftymidcap50list.csv"),
    ("NIFTYMIDCAP100", "Nifty Midcap 100", "Indices", "ind_niftymidcap100list.csv"),
    ("NIFTYMIDCAP150", "Nifty Midcap 150", "Indices", "ind_niftymidcap150list.csv"),
    ("NIFTYSMALLCAP50", "Nifty Smallcap 50", "Indices", "ind_niftysmallcap50list.csv"),
    ("NIFTYSMALLCAP100", "Nifty Smallcap 100", "Indices", "ind_niftysmallcap100list.csv"),
    ("NIFTYSMALLCAP250", "Nifty Smallcap 250", "Indices", "ind_niftysmallcap250list.csv"),
    ("NIFTYMIDSMALLCAP400", "Nifty MidSmallcap 400", "Indices", "ind_niftymidsmallcap400list.csv"),
    ("NIFTYMICROCAP250", "Nifty Microcap 250", "Indices", "ind_niftymicrocap250_list.csv"),
    ("FNO", "F&O stocks", "Indices", None),
    ("NIFTYIT", "Nifty IT", "Sectors", "ind_niftyitlist.csv"),
    ("NIFTYPHARMA", "Nifty Pharma", "Sectors", "ind_niftypharmalist.csv"),
    ("NIFTYAUTO", "Nifty Auto", "Sectors", "ind_niftyautolist.csv"),
    ("NIFTYFMCG", "Nifty FMCG", "Sectors", "ind_niftyfmcglist.csv"),
    ("NIFTYMETAL", "Nifty Metal", "Sectors", "ind_niftymetallist.csv"),
    ("NIFTYREALTY", "Nifty Realty", "Sectors", "ind_niftyrealtylist.csv"),
    ("NIFTYENERGY", "Nifty Energy", "Sectors", "ind_niftyenergylist.csv"),
    ("NIFTYMEDIA", "Nifty Media", "Sectors", "ind_niftymedialist.csv"),
    ("NIFTYPSUBANK", "Nifty PSU Bank", "Sectors", "ind_niftypsubanklist.csv"),
    ("NIFTYPVTBANK", "Nifty Private Bank", "Sectors", "ind_nifty_privatebanklist.csv"),
    ("NIFTYFIN", "Nifty Financial Services", "Sectors", "ind_niftyfinancelist.csv"),
    ("NIFTYFIN2550", "Nifty Financial Services 25/50", "Sectors", "ind_niftyfinancialservices25_50list.csv"),
    ("NIFTYFINEXBANK", "Nifty Financial Services ex-Bank", "Sectors", "ind_niftyfinancialservicesexbank_list.csv"),
    ("NIFTYHEALTHCARE", "Nifty Healthcare", "Sectors", "ind_niftyhealthcarelist.csv"),
    ("NIFTYCONSDUR", "Nifty Consumer Durables", "Sectors", "ind_niftyconsumerdurableslist.csv"),
    ("NIFTYOILGAS", "Nifty Oil & Gas", "Sectors", "ind_niftyoilgaslist.csv"),
    ("NIFTYCHEMICALS", "Nifty Chemicals", "Sectors", "ind_niftychemicals_list.csv"),
    ("NIFTYINFRA", "Nifty Infrastructure", "Sectors", "ind_niftyinfralist.csv"),
    ("NIFTYCOMMODITIES", "Nifty Commodities", "Sectors", "ind_niftycommoditieslist.csv"),
    ("NIFTYCPSE", "Nifty CPSE", "Sectors", "ind_niftycpselist.csv"),
    ("NIFTYPSE", "Nifty PSE", "Sectors", "ind_niftypselist.csv"),
    ("NIFTYMNC", "Nifty MNC", "Sectors", "ind_niftymnclist.csv"),
    ("NIFTYDEFENCE", "Nifty India Defence", "Sectors", "ind_niftyindiadefence_list.csv"),
    ("NIFTYCONSUMPTION", "Nifty India Consumption", "Sectors", "ind_niftyconsumptionlist.csv"),
    ("NIFTYSERVICES", "Nifty Services Sector", "Sectors", "ind_niftyservicelist.csv"),
    ("NIFTYMANUFACTURING", "Nifty India Manufacturing", "Sectors", "ind_niftyindiamanufacturing_list.csv"),
    ("NIFTYDIGITAL", "Nifty India Digital", "Sectors", "ind_niftyindiadigital_list.csv"),
    ("NIFTYINTERNET", "Nifty India Internet", "Sectors", "ind_niftyindiainternet_list.csv"),
    ("NIFTYTOURISM", "Nifty India Tourism", "Sectors", "ind_niftyindiatourism_list.csv"),
    ("NIFTYRAILWAYSPSU", "Nifty India Railways PSU", "Sectors", "ind_niftyindiarailwayspsu_list.csv"),
    ("NIFTYCAPMARKETS", "Nifty Capital Markets", "Sectors", "ind_niftycapitalmarkets_list.csv"),
    ("NIFTYHOUSING", "Nifty Housing", "Sectors", "ind_niftyhousing_list.csv"),
    ("NIFTYCOREHOUSING", "Nifty Core Housing", "Sectors", "ind_niftycorehousing_list.csv"),
    ("NIFTYRURAL", "Nifty Rural", "Sectors", "ind_niftyrural_list.csv"),
    ("NIFTYTRANSPORT", "Nifty Transportation & Logistics", "Sectors", "ind_niftytransportationandlogistics_list.csv"),
    ("NIFTYMOBILITY", "Nifty Mobility", "Sectors", "ind_niftymobility_list.csv"),
    ("NIFTYMSHEALTH", "Nifty MidSmall Healthcare", "Sectors", "ind_niftymidsmallhealthcare_list.csv"),
    ("NIFTYMSCONSUMPTION", "Nifty MidSmall India Consumption", "Sectors", "ind_niftymidsmallindiaconsumption_list.csv"),
    ("NIFTYIPO", "Nifty IPO", "Sectors", "ind_niftyipo_list.csv"),
    # not shown as a ready-made list (750 names); used to find industry peers for research reports
    ("NIFTYTOTALMARKET", "Nifty Total Market", None, "ind_niftytotalmarket_list.csv"),
]
LABEL = {c[0]: c[1] for c in CATALOG}
# name -> download URLs, tried in order (NSE archive first, NSE Indices site second)
LISTS = {c[0]: [ARCH + c[3], NI + c[3]] for c in CATALOG if c[3]}
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36",
      "Accept": "text/csv,*/*"}
DIR = config.DATA / "universe"
DIR.mkdir(exist_ok=True)
DAY = 24 * 3600
RETRY_AFTER_FAIL = 1800          # a failed download is retried at most every 30 min (only when someone asks)
_LAST_TRY = {}
_ERR = {}


class ListError(Exception):
    pass


def parse_csv(raw):
    """NSE index CSV -> [{symbol, name, industry}]. Header names vary a little between files."""
    rows = list(csv.DictReader(io.StringIO(raw.lstrip("﻿"))))
    out = []
    for r in rows:
        r = {(k or "").strip(): (v or "").strip() for k, v in r.items()}
        sym = r.get("Symbol")
        if not sym:
            continue
        out.append({"symbol": sym, "name": r.get("Company Name") or r.get("Company") or sym, "industry": r.get("Industry", "")})
    return out


def _download(name):
    last = None
    for url in LISTS[name]:
        try:
            raw = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30).read().decode("utf-8", "replace")
            data = parse_csv(raw)
            if data:
                return data, url
            last = f"{url.split('/')[2]} answered without a stock list"
        except Exception as e:
            last = f"{url.split('/')[2]}: {e}"
    raise ListError(last or "download failed")


def _load(name):
    """(rows, meta) from the daily cache, refreshing on demand when the copy is older than a day."""
    if name not in LISTS:
        raise KeyError(name)
    p, mp = DIR / f"{name}.json", DIR / f"{name}.meta.json"
    now = time.time()
    fresh = p.exists() and now - p.stat().st_mtime < DAY
    if not fresh and now - _LAST_TRY.get(name, 0) > RETRY_AFTER_FAIL:
        _LAST_TRY[name] = now
        try:
            data, url = _download(name)
            p.write_text(json.dumps(data))
            mp.write_text(json.dumps({"source": url, "downloaded": now}))
            _ERR.pop(name, None)
        except Exception as e:
            _ERR[name] = str(e)[:200]
    if not p.exists():
        raise ListError(f"Could not download the {LABEL.get(name, name)} list from NSE ({_ERR.get(name, 'no copy saved yet')}). Try again later.")
    try:
        meta = json.loads(mp.read_text())
    except Exception:
        meta = {"source": LISTS[name][0], "downloaded": p.stat().st_mtime}
    asof = p.stat().st_mtime
    meta.update(asof=asof, stale=now - asof > DAY, error=_ERR.get(name))
    return json.loads(p.read_text()), meta


def members(name):
    """[{symbol, name, industry, key}] for an index list; FNO = every stock with live futures."""
    name = name.upper()
    if name == "FNO":
        I.ensure()
        seen, out = set(), []
        for i in I.LIST:
            if i["exch"] == "NFO" and i["itype"] == "FUTSTK" and i["name"] not in seen:
                seen.add(i["name"])
                s = I.underlying_spot(i["name"])
                if s:
                    out.append({"symbol": i["name"], "name": i["name"], "industry": _industry(i["name"]), "key": s["key"]})
        return sorted(out, key=lambda r: r["symbol"])
    data, _ = _load(name)
    I.ensure()
    out = []
    for r in data:
        ins = I.BY_KEY.get(_eq_key(r["symbol"]))
        if ins:
            out.append({**r, "key": ins["key"]})
    return out


def catalog():
    """Ready-made watchlists for the list menu: [{name, label, group, cached}] (cached = date of the saved copy)."""
    out = []
    for name, label, group, f in CATALOG:
        if not group:
            continue
        p = DIR / f"{name}.json"
        out.append({"name": name, "label": label, "group": group, "cached": p.stat().st_mtime if p.exists() else None})
    return out


def preset(name):
    """One ready-made list with its source and date, members carrying their instrument so the UI needs no lookups."""
    name = name.upper()
    if name not in LABEL or not next(c for c in CATALOG if c[0] == name)[2]:
        raise KeyError(name)
    if name == "FNO":
        mem = members("FNO")
        meta = {"source": "Angel One instrument master (stocks with live futures)", "asof": I.STATE.get("file_time") or time.time(),
                "stale": False, "error": None}
        missing = []
    else:
        data, meta = _load(name)
        I.ensure()
        mem, missing = [], []
        for r in data:
            ins = I.BY_KEY.get(_eq_key(r["symbol"]))
            if ins:
                mem.append({**r, "key": ins["key"]})
            else:
                missing.append(r["symbol"])
    for m in mem:
        m["ins"] = I.BY_KEY.get(m["key"])
    return {"name": name, "label": LABEL[name], "count": len(mem), "members": mem, "missing": missing, **meta}


_EQ = {}


def _eq_key(sym):
    if not _EQ or len(_EQ) < 100:
        for i in I.LIST:
            if i["exch"] == "NSE" and i["type"] == "EQ":
                _EQ.setdefault(i["display"], i["key"])
    return _EQ.get(sym)


_IND = {}


def _industry(sym):
    if not _IND:
        p = DIR / "NIFTY500.json"
        if p.exists():
            for r in json.loads(p.read_text()):
                _IND[r["symbol"]] = r.get("industry", "")
    return _IND.get(sym, "")


def industry_pool(sym):
    """(industry, [symbols in the same NSE industry]) from the broadest cached list available (for peer search)."""
    for name in ("NIFTYTOTALMARKET", "NIFTY500"):
        try:
            data, _ = _load(name)
        except Exception:
            continue
        ind = next((r.get("industry") for r in data if r["symbol"] == sym), None)
        if ind:
            return ind, [r["symbol"] for r in data if r.get("industry") == ind and r["symbol"] != sym]
    return None, []

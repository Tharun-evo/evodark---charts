"""Company logos for the watchlist and symbol lists (TradingView-style round logos).

Stocks: the company's website domain comes from a built-in NSE symbol -> domain map, else from Yahoo Finance's
assetProfile (research.py). The site's icon is fetched once from a public favicon service (Google s2 / DuckDuckGo),
the largest one kept and cached on disk in data/logos/. Only the company domain is sent to those services, never
anything about the user.

Indices, crypto, forex and commodities get simple original SVG badges; anything without a logo gets a letter circle.
"""
import concurrent.futures as cf
import json
import re
import struct
import threading
import time
import urllib.parse
import urllib.request

from . import config

DIR = config.DATA / "logos"
NEG_TTL = 7 * 86400            # retry a symbol without a logo after a week
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
BADGE = ["#2962ff", "#089981", "#f23645", "#ff9800", "#9c27b0", "#00bcd4"]

# NSE symbol -> company website (Nifty 100 and other frequently watched names). Others are looked up on Yahoo.
DOMAINS = {
    "ABB": "abb.com", "ADANIENSOL": "adanienergysolutions.com", "ADANIENT": "adanienterprises.com", "ADANIGREEN": "adanigreenenergy.com",
    "ADANIPORTS": "adaniports.com", "ADANIPOWER": "adanipower.com", "AMBUJACEM": "ambujacement.com", "APOLLOHOSP": "apollohospitals.com",
    "ASIANPAINT": "asianpaints.com", "DMART": "dmartindia.com", "AXISBANK": "axisbank.com", "BSE": "bseindia.com",
    "BAJAJ-AUTO": "bajajauto.com", "BAJFINANCE": "bajajfinserv.in", "BAJAJFINSV": "bajajfinserv.in", "BAJAJHLDNG": "bajajholdings.in",
    "BANKBARODA": "bankofbaroda.in", "BEL": "bel-india.in", "BPCL": "bharatpetroleum.in", "BHARTIARTL": "airtel.in",
    "BOSCHLTD": "bosch.in", "BRITANNIA": "britannia.co.in", "CGPOWER": "cgglobal.com", "CANBK": "canarabank.com",
    "CHOLAFIN": "cholamandalam.com", "CIPLA": "cipla.com", "COALINDIA": "coalindia.in", "CUMMINSIND": "cumminsindia.com",
    "DLF": "dlf.in", "DIVISLAB": "divislabs.com", "DRREDDY": "drreddys.com", "EICHERMOT": "eicher.in", "ETERNAL": "eternal.com",
    "ZOMATO": "zomato.com", "GAIL": "gailonline.com", "GODREJCP": "godrejcp.com", "GRASIM": "grasim.com", "HCLTECH": "hcltech.com",
    "HDFCAMC": "hdfcfund.com", "HDFCBANK": "hdfcbank.com", "HDFCLIFE": "hdfclife.com", "HINDALCO": "hindalco.com",
    "HAL": "hal-india.co.in", "HINDUNILVR": "hul.co.in", "HINDZINC": "hzlindia.com", "POWERINDIA": "hitachienergy.com",
    "HYUNDAI": "hyundai.com", "ICICIBANK": "icicibank.com", "ITC": "itcportal.com", "IOC": "iocl.com", "IRFC": "irfc.co.in",
    "INFY": "infosys.com", "INDIGO": "goindigo.in", "JSWSTEEL": "jsw.in", "JINDALSTEL": "jindalsteel.com", "JIOFIN": "jfs.in",
    "KOTAKBANK": "kotak.com", "LTM": "ltimindtree.com", "LTIM": "ltimindtree.com", "LT": "larsentoubro.com", "M&M": "mahindra.com",
    "MARUTI": "marutisuzuki.com", "MAXHEALTH": "maxhealthcare.in", "MAZDOCK": "mazagondock.in", "MUTHOOTFIN": "muthootfinance.com",
    "NTPC": "ntpc.co.in", "NESTLEIND": "nestle.in", "ONGC": "ongcindia.com", "PIDILITIND": "pidilite.com", "POLYCAB": "polycab.com",
    "PFC": "pfcindia.com", "POWERGRID": "powergrid.in", "PNB": "pnbindia.in", "RELIANCE": "ril.com", "SBILIFE": "sbilife.co.in",
    "MOTHERSON": "motherson.com", "SHRIRAMFIN": "shriramfinance.in", "ENRIN": "siemens-energy.com", "SIEMENS": "siemens.com",
    "SOLARINDS": "solargroup.com", "SBIN": "sbi.co.in", "SUNPHARMA": "sunpharma.com", "TVSMOTOR": "tvsmotor.com",
    "TATACAP": "tatacapital.com", "TCS": "tcs.com", "TATACONSUM": "tataconsumer.com", "TMCV": "tatamotors.com", "TMPV": "tatamotors.com",
    "TATAMOTORS": "tatamotors.com", "TATAPOWER": "tatapower.com", "TATASTEEL": "tatasteel.com", "TECHM": "techmahindra.com",
    "TITAN": "titancompany.in", "TORNTPHARM": "torrentpharma.com", "TRENT": "trentlimited.com", "ULTRACEMCO": "ultratechcement.com",
    "UNIONBANK": "unionbankofindia.co.in", "VBL": "varunbeverages.com", "VEDL": "vedantalimited.com", "IDEA": "myvi.in",
    "WIPRO": "wipro.com", "ZYDUSLIFE": "zyduslife.com", "IRCTC": "irctc.co.in", "YESBANK": "yesbank.in", "IDFCFIRSTB": "idfcfirstbank.com",
    "INDUSINDBK": "indusind.com", "BANDHANBNK": "bandhanbank.com", "FEDERALBNK": "federalbank.co.in", "AUBANK": "aubank.in",
    "SBICARD": "sbicard.com", "ICICIPRULI": "iciciprulife.com", "ICICIGI": "icicilombard.com", "LICI": "licindia.in",
    "HEROMOTOCO": "heromotocorp.com", "TATAELXSI": "tataelxsi.com", "PERSISTENT": "persistent.com", "COFORGE": "coforge.com",
    "MPHASIS": "mphasis.com", "LTTS": "ltts.com", "NAUKRI": "infoedge.in", "DABUR": "dabur.com", "MARICO": "marico.com",
    "COLPAL": "colgatepalmolive.co.in", "HAVELLS": "havells.com", "VOLTAS": "voltas.com", "BERGEPAINT": "bergerpaints.com",
    "SHREECEM": "shreecement.com", "ACC": "acclimited.com", "LUPIN": "lupin.com", "AUROPHARMA": "aurobindo.com", "BIOCON": "biocon.com",
    "ASHOKLEY": "ashokleyland.com", "BHEL": "bhel.com", "SAIL": "sail.co.in", "NMDC": "nmdc.co.in", "HINDPETRO": "hindustanpetroleum.com",
    "PAGEIND": "pageind.com", "JUBLFOOD": "jubilantfoodworks.com", "MCX": "mcxindia.com", "ANGELONE": "angelone.in",
    "POLICYBZR": "policybazaar.com", "DIXON": "dixoninfo.com", "PAYTM": "paytm.com", "NYKAA": "nykaa.com", "ABCAPITAL": "adityabirlacapital.com",
    "TATACOMM": "tatacommunications.com", "TATACHEM": "tatachemicals.com", "INDHOTEL": "ihcltata.com", "GODREJPROP": "godrejproperties.com",
    "OBEROIRLTY": "oberoirealty.com", "LODHA": "lodhagroup.com", "PIIND": "piindustries.com", "SRF": "srf.com", "UPL": "upl-ltd.com",
    "MRF": "mrftyres.com", "APOLLOTYRE": "apollotyres.com", "BALKRISIND": "bkt-tires.com", "ESCORTS": "escortskubota.com",
    "SUZLON": "suzlon.com", "NHPC": "nhpcindia.com", "RECLTD": "recindia.nic.in", "IREDA": "ireda.in", "RVNL": "rvnl.org",
    "BANKINDIA": "bankofindia.co.in", "INDIANB": "indianbank.in", "LICHSGFIN": "lichousing.com", "MANAPPURAM": "manappuram.com",
    "KPITTECH": "kpit.com", "OFSS": "oracle.com", "CDSL": "cdslindia.com", "KAYNES": "kaynestechnology.co.in",
    "DEEPAKNTR": "godeepak.com", "SWIGGY": "swiggy.com", "UNITDSPR": "diageoindia.com",
    "ZEEL": "zee.com", "SUNTV": "suntv.in", "PVRINOX": "pvrcinemas.com", "IGL": "iglonline.net", "PETRONET": "petronetlng.in",
}

_LOCK = threading.Lock()
_INFLIGHT = {}
_POOL = cf.ThreadPoolExecutor(max_workers=4, thread_name_prefix="logo")
_DOMAINS_FILE = DIR / "domains.json"


def _safe(name):
    return re.sub(r"[^A-Za-z0-9_.-]", "_", name)[:80]


def _http(url, timeout=6):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "image/*,*/*;q=0.5"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.headers.get("Content-Type", ""), r.read(200_000)


def image_size(b):
    """(width, height) of a PNG / ICO / JPEG / GIF blob without an imaging library; None if not an image."""
    if b[:8] == b"\x89PNG\r\n\x1a\n" and len(b) > 24:
        return struct.unpack(">II", b[16:24])
    if b[:4] == b"\x00\x00\x01\x00" and len(b) > 8:            # ICO: largest entry (0 means 256)
        n, best = struct.unpack("<H", b[4:6])[0], 0
        for i in range(min(n, 32)):
            o = 6 + 16 * i
            if o + 2 > len(b):
                break
            w = b[o] or 256
            best = max(best, w)
        return (best, best) if best else None
    if b[:6] in (b"GIF87a", b"GIF89a"):
        return struct.unpack("<HH", b[6:10])
    if b[:2] == b"\xff\xd8":
        i = 2
        while i + 9 < len(b):
            if b[i] != 0xFF:
                i += 1
                continue
            m, ln = b[i + 1], struct.unpack(">H", b[i + 2:i + 4])[0]
            if m in (0xC0, 0xC1, 0xC2):
                h, w = struct.unpack(">HH", b[i + 5:i + 9])
                return w, h
            i += 2 + ln
    if b.lstrip()[:5] in (b"<svg ", b"<?xml") and b"<svg" in b[:400]:
        return (64, 64)
    return None


def _mime(b):
    return ("image/png" if b[:4] == b"\x89PNG" else "image/x-icon" if b[:4] == b"\x00\x00\x01\x00" else "image/gif" if b[:3] == b"GIF"
            else "image/jpeg" if b[:2] == b"\xff\xd8" else "image/svg+xml")


def favicon(domain):
    """Largest icon the public favicon services have for a domain (bytes) or None."""
    domain = domain.lower().strip().removeprefix("http://").removeprefix("https://").split("/")[0].removeprefix("www.")
    if not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", domain):
        return None
    cands = []
    for host in ("www." + domain, domain):
        u = ("https://t0.gstatic.com/faviconV2?client=SOCIAL&type=FAVICON&fallback_opts=TYPE,SIZE,URL&size=64&url="
             + urllib.parse.quote("https://" + host, safe=""))
        try:
            st, _, b = _http(u)
            if st == 200 and image_size(b):
                cands.append(b)
                if image_size(b)[0] >= 48:
                    break
        except Exception:
            pass
    if not cands or max(image_size(b)[0] for b in cands) < 32:
        try:
            st, _, b = _http(f"https://icons.duckduckgo.com/ip3/{domain}.ico")
            if st == 200 and image_size(b):
                cands.append(b)
        except Exception:
            pass
    return max(cands, key=lambda b: image_size(b)[0]) if cands else None


def _domains():
    try:
        return json.loads(_DOMAINS_FILE.read_text())
    except Exception:
        return {}


def domain_for(sym):
    sym = sym.upper()
    if sym in DOMAINS:
        return DOMAINS[sym]
    known = _domains()
    if sym in known:
        return known[sym] or None
    web = None
    try:
        from . import research
        prof = research.parse_y_summary(research.fetch_y_summary(sym + ".NS"))["profile"]
        web = prof.get("website")
    except Exception:
        web = None
    dom = urllib.parse.urlparse(web).netloc.removeprefix("www.") if web and "://" in web else (web or "").removeprefix("www.")
    with _LOCK:
        known = _domains()
        known[sym] = dom or ""
        DIR.mkdir(parents=True, exist_ok=True)
        _DOMAINS_FILE.write_text(json.dumps(known, indent=0, sort_keys=True))
    return dom or None


def _fetch(sym):
    """Background job: find the domain, fetch the icon, store it (or a negative marker)."""
    DIR.mkdir(parents=True, exist_ok=True)
    dom = domain_for(sym)
    b = favicon(dom) if dom else None
    base = DIR / _safe(sym)
    if b:
        (DIR / (_safe(sym) + ".img")).write_bytes(b)
        base.with_suffix(".none").unlink(missing_ok=True)
    else:
        base.with_suffix(".none").write_text(str(int(time.time())))
    return b


def cached(sym):
    """(bytes or None, known): known=False when nothing is cached yet (or the negative marker expired)."""
    p = DIR / (_safe(sym) + ".img")
    if p.exists():
        return p.read_bytes(), True
    neg = DIR / (_safe(sym) + ".none")
    if neg.exists():
        try:
            if time.time() - float(neg.read_text() or 0) < NEG_TTL:
                return None, True
        except Exception:
            pass
    return None, False


def fetch_async(sym):
    """Start (or join) the background fetch for a symbol; returns a concurrent.futures.Future."""
    with _LOCK:
        f = _INFLIGHT.get(sym)
        if f is None or f.done():
            f = _POOL.submit(_fetch, sym)
            _INFLIGHT[sym] = f
            f.add_done_callback(lambda _f, s=sym: _INFLIGHT.pop(s, None))
        return f


# ---------------------------------------------------------------- badges (original SVG, no external assets)
def _svg(body, bg, rx=32):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="{rx}" fill="{bg}"/>{body}</svg>').encode()


def _text(t, size=None, color="#fff"):
    size = size or {1: 34, 2: 28, 3: 22, 4: 17}.get(len(t), 15)
    t = t.replace("&", "&amp;").replace("<", "&lt;")
    return (f'<text x="32" y="33" text-anchor="middle" dominant-baseline="central" font-family="-apple-system,Segoe UI,Roboto,Arial,sans-serif" '
            f'font-size="{size}" font-weight="700" fill="{color}">{t}</text>')


def letter_badge(display):
    d = (display or "?").strip() or "?"
    return _svg(_text(d[0].upper()), BADGE[ord(d[0]) % 6])


CRYPTO = {"BTC": "#f7931a", "ETH": "#627eea", "SOL": "#9945ff", "BNB": "#f3ba2f", "XRP": "#23292f", "DOGE": "#c2a633", "ADA": "#0033ad",
          "USDT": "#26a17b", "USDC": "#2775ca", "LTC": "#345d9d", "DOT": "#e6007a", "AVAX": "#e84142", "TRX": "#eb0029", "LINK": "#2a5ada",
          "MATIC": "#8247e5", "POL": "#8247e5", "SHIB": "#e0a100", "TON": "#0098ea", "XLM": "#14b6e7", "BCH": "#8dc351"}
METALS = {"XAU": ("#d4a017", "Au"), "XAG": ("#9ea7b3", "Ag"), "XPT": ("#7d8a96", "Pt"), "XPD": ("#6c7a89", "Pd")}


INDEX_LABELS = {"NIFTY": "N50", "NIFTY50": "N50", "NIFTYBANK": "BNK", "BANKNIFTY": "BNK", "FINNIFTY": "FIN", "NIFTYFINSERVICE": "FIN",
                "NIFTYFINSERV": "FIN", "MIDCPNIFTY": "MID", "NIFTYMIDSELECT": "MID", "NIFTYNEXT50": "NN50", "NIFTYIT": "IT", "NIFTYAUTO": "AUTO",
                "NIFTYPHARMA": "PHA", "NIFTYFMCG": "FMCG", "NIFTYMETAL": "MET", "NIFTYREALTY": "RLT", "NIFTYENERGY": "NRG", "NIFTYMEDIA": "MED",
                "NIFTYPSUBANK": "PSU", "NIFTYPVTBANK": "PVT", "NIFTY100": "N100", "NIFTY200": "N200", "NIFTY500": "N500", "NIFTYMIDCAP100": "M100",
                "NIFTYMIDCAP50": "M50", "NIFTYSMALLCAP100": "S100", "NIFTYSMLCAP100": "S100", "INDIAVIX": "VIX", "SENSEX": "SX", "BANKEX": "BKX",
                "SENSEX50": "SX50", "BSE100": "B100", "BSE500": "B500"}


def index_badge(name):
    k = re.sub(r"[^A-Z0-9]", "", (name or "").upper())
    label = INDEX_LABELS.get(k)
    if not label:
        rest = k.removeprefix("NIFTY")
        label = ("N" + rest[:3]) if k.startswith("NIFTY") and rest else (k[:3] or "IDX")
    return _svg(_text(label[:4]), "#1e3a8a")


def crypto_badge(display):
    d = (display or "").upper()
    base = next((c for c in sorted(CRYPTO, key=len, reverse=True) if d.startswith(c)), None) or re.sub(r"(USDT|USDC|USD|EUR|INR|BTC)$", "", d)[:4] or "?"
    return _svg(_text(base[:4]), CRYPTO.get(base, "#5b21b6"))


def forex_badge(display):
    d = re.sub(r"[^A-Z]", "", (display or "").upper())
    if d[:3] in METALS:
        col, sym = METALS[d[:3]]
        return _svg(_text(sym, 28, "#1a1a1a" if d[:3] == "XAU" else "#fff"), col)
    return _svg(_text(d[:3] or "FX", 22), "#0f766e")


def badge_for(ins):
    exch, typ = ins.get("exch", ""), ins.get("type", "")
    if typ == "INDEX":
        return index_badge(ins.get("name") or ins.get("display"))
    if typ in ("FOREX", "COMMODITY", "FX", "CFD"):
        return forex_badge(ins.get("display"))
    if exch in ("BINANCE", "KRAKEN", "MT5") or typ == "CRYPTO":
        return crypto_badge(ins.get("display")) if typ == "CRYPTO" or exch == "BINANCE" else forex_badge(ins.get("display"))
    if typ == "SPOT" or exch in ("MCX", "CDS"):
        return forex_badge(ins.get("display")) if (ins.get("display") or "").upper().startswith(("XAU", "XAG")) else None
    return None


def company_symbol(ins):
    """NSE/BSE trading symbol whose company logo applies (stocks, and futures/options on a stock)."""
    exch, typ = ins.get("exch", ""), ins.get("type", "")
    if typ == "EQ" and exch in ("NSE", "BSE"):
        return (ins.get("display") or "").upper() or None
    if typ in ("FUT", "OPT") and exch in ("NFO", "BFO"):
        nm = (ins.get("name") or "").upper()
        if nm and not nm.startswith(("NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "SENSEX", "BANKEX")):
            return nm
    return None
